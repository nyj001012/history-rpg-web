"""Fenced progress saves for standalone MongoDB."""

from copy import deepcopy
from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from ..domain.documents.progress_saves import ProgressSnapshotDocument


class MongoProgressSaveStore:
    def __init__(self, database):
        self.progress = database["progress_saves"]
        self.coordinators = database["progress_save_coordinators"]
        self.playthroughs = database["playthroughs"]
        self.endings = database["clear_endings"]

    @staticmethod
    def _key(owner_id: str, chapter_id: str) -> dict:
        return {"user_id": owner_id, "chapter_id": chapter_id}

    async def _coordinator(self, key: dict) -> dict:
        try:
            return await self.coordinators.find_one_and_update(
                {"_id": key}, {"$setOnInsert": {"version": 0, "run_order": 0, "latest": 0}},
                upsert=True, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            return await self.coordinators.find_one({"_id": key})

    async def allocate_run_order(self, owner_id: str, chapter_id: str) -> int:
        key = self._key(owner_id, chapter_id)
        await self._coordinator(key)
        result = await self.coordinators.find_one_and_update(
            {"_id": key}, {"$inc": {"run_order": 1}}, return_document=ReturnDocument.AFTER,
        )
        return result["run_order"]

    async def _idle(self, key: dict, *, continue_after_archive_failure: bool = False) -> dict:
        row = await self._coordinator(key)
        while row.get("intent") is not None:
            intent = row["intent"]
            try:
                await self._complete(key, intent)
            except PyMongoError:
                if not continue_after_archive_failure or intent["kind"] not in ("archive", "delete"):
                    raise
                current = await self.coordinators.find_one({"_id": key, "intent.id": intent["id"]})
                if current is not None:
                    raise
            row = await self.coordinators.find_one({"_id": key})
        return row

    async def pending_turn(self, owner_id: str, chapter_id: str, session_id: str) -> dict | None:
        row = await self.coordinators.find_one({
            "_id": self._key(owner_id, chapter_id),
            "intent.kind": "turn",
            "intent.match.playthrough_id": session_id,
        })
        return row["intent"] if row else None

    async def recover_turn(self, owner_id: str, chapter_id: str, session_id: str) -> bool:
        intent = await self.pending_turn(owner_id, chapter_id, session_id)
        if intent is None:
            return False
        await self._complete_turn(self._key(owner_id, chapter_id), intent)
        return True

    async def _bind(self, key: dict, row: dict, intent: dict) -> bool:
        try:
            result = await self.coordinators.update_one(
                {"_id": key, "version": row["version"], "intent": {"$exists": False}},
                {"$set": {"intent": intent}, "$inc": {"version": 1}},
            )
            return result.modified_count == 1
        except PyMongoError:
            current = await self.coordinators.find_one({"_id": key})
            if current and (current.get("intent") or {}).get("id") == intent["id"]:
                return True
            raise

    async def _finish(self, key: dict, intent: dict, run_order: int | None = None) -> None:
        update = {"$unset": {"intent": ""}, "$inc": {"version": 1}}
        if run_order is not None:
            update["$max"] = {"latest": run_order}
        await self.coordinators.update_one({"_id": key, "intent.id": intent["id"]}, update)

    async def _complete(self, key: dict, intent: dict) -> bool:
        if intent["kind"] == "turn":
            return await self._complete_turn(key, intent)
        if intent["kind"] == "rewind":
            return await self._complete_rewind(key, intent)
        if intent["kind"] == "archive":
            await self._complete_archive(key, intent)
            return True
        if intent["kind"] == "delete":
            try:
                await self.progress.delete_one(intent["match"])
            except PyMongoError:
                try:
                    remaining = await self.progress.find_one(intent["match"], {"_id": 1})
                except PyMongoError:
                    await self._finish(key, intent)
                    raise
                if remaining is not None:
                    await self._finish(key, intent)
                    raise
            await self._finish(key, intent)
            return True
        return await self._complete_save(key, intent)

    async def read_resume_slot(self, owner_id: str, chapter_id: str) -> tuple[int, dict | None]:
        key = self._key(owner_id, chapter_id)
        current = await self._idle(key, continue_after_archive_failure=True)
        return current["version"], await self.progress.find_one(key)

    async def rewind_playthrough(
        self, owner_id: str, chapter_id: str, version: int, match: dict, update: list[dict],
        operation_id: str,
    ) -> bool:
        key = self._key(owner_id, chapter_id)
        intent = {"id": operation_id, "kind": "rewind", "match": match, "update": update}
        if not await self._bind(key, {"version": version}, intent):
            return False
        return await self._complete_rewind(key, intent)

    async def _complete_rewind(self, key: dict, intent: dict) -> bool:
        # The update changes the generation in its match, so a retried intent
        # can never rewind again after a new turn or a later rewind.
        result = await self.playthroughs.update_one(intent["match"], intent["update"])
        committed = result.matched_count or await self.playthroughs.find_one(
            {**key, "playthrough_id": intent["match"]["playthrough_id"], "rewind_operation": intent["id"]},
            {"_id": 1},
        )
        await self._finish(key, intent)
        return bool(committed)

    async def _complete_turn(self, key: dict, intent: dict) -> bool:
        match = intent["match"]
        # The old committed turn is itself the fence for retries and resumed writers.
        try:
            result = await self.playthroughs.update_one(match, intent["update"])
            if result.matched_count:
                await self._finish(key, intent)
                return True
        except PyMongoError:
            fenced = await self.playthroughs.update_one(
                match, {"$set": {"last_save_turn_operation": intent["abort_id"]}},
            )
            if fenced.modified_count:
                await self._finish(key, intent)
                raise
        marker = f"committed_turn_operations.{match['state.turn'] + 1}"
        committed = await self.playthroughs.find_one(
            {"playthrough_id": match["playthrough_id"], marker: intent["id"]}, {"_id": 1},
        ) is not None
        await self._finish(key, intent)
        return committed

    async def commit_turn(self, owner_id: str, chapter_id: str, match: dict, update: dict) -> bool:
        key = self._key(owner_id, chapter_id)
        operation_id = ObjectId()
        update = deepcopy(update)
        markers = {
            "last_save_turn_operation": operation_id,
            f"committed_turn_operations.{match['state.turn'] + 1}": operation_id,
        }
        if isinstance(update, list):
            update.append({"$set": markers})
        else:
            update["$set"].update(markers)
        while True:
            current = await self._idle(key, continue_after_archive_failure=True)
            target = await self.playthroughs.find_one(match, {"last_save_turn_operation": 1})
            if target is None:
                return False
            fence = target.get("last_save_turn_operation", {"$exists": False})
            intent = {
                "id": operation_id, "abort_id": ObjectId(), "kind": "turn",
                "match": {**match, "last_save_turn_operation": fence}, "update": update,
            }
            if await self._bind(key, current, intent):
                return await self._complete_turn(key, intent)

    async def _complete_save(self, key: dict, intent: dict) -> bool:
        match, document = intent["match"], intent["document"]
        publication = {"_id": match["_id"], "operation_id": intent["id"]}
        try:
            published = await self.progress.update_one(
                match, {"$set": {**document, "operation_id": intent["id"]}, "$inc": {"version": 1}},
            )
            if not published.matched_count and not await self.progress.find_one(publication):
                await self._finish(key, intent)
                return False
        except PyMongoError:
            confirmation = await self.progress.find_one(publication)
            if not confirmation or any(confirmation.get(field) != value for field, value in document.items()):
                # Fence the failed publication before allowing a different operation.
                fenced = await self.progress.update_one(match, {"$inc": {"version": 1}})
                if fenced.modified_count:
                    await self._finish(key, intent)
                    raise
                confirmation = await self.progress.find_one(publication)
                if not confirmation or any(
                    confirmation.get(field) != value for field, value in document.items()
                ):
                    raise
        await self.playthroughs.update_one(
            {"playthrough_id": document["playthrough_id"], "user_id": document["user_id"]},
            {"$max": {"saved_turn": document["turn"]}},
        )
        await self._finish(key, intent, document["run_order"])
        return True

    async def save_if_current(
        self, owner_id: str, snapshot: ProgressSnapshotDocument, *,
        rewind_operation: str | None = None, image_stage: str | None = None,
    ) -> str:
        key = self._key(owner_id, snapshot.chapter_id)
        while True:
            current = await self._idle(key, continue_after_archive_failure=True)
            original = await self.playthroughs.find_one({
                **key, "playthrough_id": snapshot.session_id,
            }, {"status": 1, "state.turn": 1, "run_order": 1, "rewind_operation": 1})
            if not original:
                return "session_not_found"
            if original["status"] != "active":
                return "session_ended"
            if original["state"]["turn"] != snapshot.turn or original.get("rewind_operation") != rewind_operation:
                return "turn_mismatch"
            if not original.get("run_order"):
                return "save_failed"
            run_order = original["run_order"]
            if current["latest"] > run_order:
                return "save_superseded"
            slot = await self.progress.find_one(key, {"version": 1, "playthrough_id": 1, "turn": 1, "run_order": 1})
            if slot and slot["run_order"] > run_order:
                return "save_superseded"
            if slot and slot["playthrough_id"] == snapshot.session_id and slot["turn"] == snapshot.turn:
                return "saved"

            new_slot = slot is None
            if new_slot:
                slot = {"_id": ObjectId(), "version": 0}
                await self.progress.insert_one(slot)
            intent = {
                "id": ObjectId(), "kind": "save",
                "match": {"_id": slot["_id"], "version": slot["version"]},
                "document": {
                    **key, "playthrough_id": snapshot.session_id, "run_order": run_order,
                    "turn": snapshot.turn, "snapshot": snapshot.model_dump(),
                    "image_stage": image_stage,
                    # PyMongo decodes BSON datetimes as naive UTC by default.
                    "saved_at": datetime.now(UTC).replace(tzinfo=None, microsecond=0),
                },
            }
            if await self._bind(key, current, intent):
                if await self._complete_save(key, intent):
                    return "saved"
            elif new_slot:
                await self.progress.delete_one({"_id": slot["_id"], "version": 0})

    async def _complete_archive(self, key: dict, intent: dict) -> None:
        ending = dict(intent["ending"])
        query = {"playthrough_id": ending["playthrough_id"]}
        try:
            await self.endings.insert_one(ending)
        except PyMongoError:
            try:
                known = await self.endings.find_one(query)
            except PyMongoError:
                await self._finish(key, intent)
                raise
            if known is None:
                # The completed playthrough retains the archive intent for retry.
                await self._finish(key, intent)
                raise
            if known.get("snapshot") != ending["snapshot"] or any(
                known.get(key) != ending[key] for key in ("user_id", "chapter_id", "ending_code")
            ):
                await self._finish(key, intent)
                raise
        # Keep archive confirmation independent of progress cleanup. The
        # playthrough marker remains until both operations have succeeded.
        await self._finish(key, intent)

    async def archive_once(self, ending: dict) -> None:
        key = self._key(ending["user_id"], ending["chapter_id"])
        intent = {"id": ObjectId(), "kind": "archive", "ending": ending}
        while True:
            current = await self._idle(key)
            if await self._bind(key, current, intent):
                await self._complete_archive(key, intent)
                return

    async def delete_for_archived_run(self, owner_id: str, chapter_id: str, session_id: str) -> None:
        key = self._key(owner_id, chapter_id)
        while True:
            current = await self._idle(key)
            match = {**key, "playthrough_id": session_id}
            slot = await self.progress.find_one(match, {"version": 1})
            if slot is None:
                return
            intent = {
                "id": ObjectId(), "kind": "delete",
                "match": {**match, "_id": slot["_id"], "version": slot["version"]},
            }
            if await self._bind(key, current, intent):
                await self._complete(key, intent)
                return
