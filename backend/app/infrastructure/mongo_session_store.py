from asyncio import AbstractEventLoop, CancelledError, Lock, get_running_loop
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from secrets import token_urlsafe
from typing import Any
from weakref import WeakKeyDictionary, WeakValueDictionary

from bson import ObjectId
from pydantic import TypeAdapter
from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase

from ..domain.chapter.config import ChapterConfig
from ..domain.chapter.constants import CHAPTERS
from ..domain.chapter.image_style import ChapterImageStyleSelection, ImageStyleId, Invalid, Unregistered, Valid
from ..domain.documents import (
    COLLECTION_CHAPTERS,
    COLLECTION_CLEAR_ENDINGS,
    COLLECTION_PLAY_LOGS,
    COLLECTION_PLAYTHROUGHS,
    ClearEndingDocument,
    PlayLogDocument,
    PlaythroughDocument,
)
from ..domain.documents.scene_images import PlaythroughSceneImagesDocument
from ..domain.session.exceptions import SessionNotFound
from ..domain.session.game_session import GameSession, ReportRecord, TurnRecord
from ..domain.session.scene_images import Playthrough, freeze_appearance
from ..schemas.persona import Opening, Persona, PlayerStats
from ..schemas.responses import RecordedStart, RecordedTurn, StartResponse, TurnResponse
from .scene_image_store import make_scene_update


# Stores on the same event loop share locks without retaining idle session IDs.
_SESSION_LOCKS: WeakKeyDictionary[
    AbstractEventLoop, WeakValueDictionary[str, Lock]
] = WeakKeyDictionary()


def _session_lock(session_id: str) -> Lock:
    loop = get_running_loop()
    locks = _SESSION_LOCKS.get(loop)
    if locks is None:
        locks = WeakValueDictionary()
        _SESSION_LOCKS[loop] = locks
    lock = locks.get(session_id)
    if lock is None:
        lock = Lock()
        locks[session_id] = lock
    return lock


def _restore_stats(data: dict[str, Any]) -> PlayerStats:
    if "stats" in data:
        return PlayerStats.model_validate(data["stats"])
    return PlayerStats(trust=data["current_trust"], wealth=35, influence=35)


def _session_state(session: GameSession) -> dict[str, Any]:
    return {
        "turn": session.turn,
        "persona": [item.model_dump() for item in session.persona],
        "stats": session.stats.model_dump(),
        **({"opening": session.first_scene.model_dump(
               exclude={"persona", "scene_entry_turn", "scene_image"},
           )}
           if session.first_scene is not None else {}),
        "current_trust": session.current_trust,
        "scene_id": session.scene_id,
        "ending": session.ending,
    }


def _play_log(record: TurnRecord, created_at: datetime) -> PlayLogDocument:
    response = record.response
    return PlayLogDocument(
        playthrough_id=response.session_id,
        chapter_id=response.chapter_id,
        turn_number=record.turn,
        player_input=record.player_input,
        narrative=response.narrative,
        tendency=response.tendency,
        trust_delta=response.trust_delta,
        scene_id=response.scene_id,
        asset_key=response.asset_key,
        choices=response.choices,
        payload=response.model_dump(include={"current_trust", "ending", "persona", "stats", "report"}),
        created_at=created_at,
    )


def _turn_record(log: PlayLogDocument) -> TurnRecord:
    model = TurnResponse if "report" in log.payload else RecordedTurn
    return TurnRecord(
        turn=log.turn_number,
        player_input=log.player_input,
        response=model(
            **({"report": log.payload["report"]} if "report" in log.payload else {}),
            session_id=log.playthrough_id,
            chapter_id=log.chapter_id,
            turn=log.turn_number,
            narrative=log.narrative,
            tendency=log.tendency,
            trust_delta=log.trust_delta,
            current_trust=log.payload["current_trust"],
            persona=log.payload.get("persona", []),
            stats=_restore_stats(log.payload),
            scene_id=log.scene_id,
            asset_key=log.asset_key,
            ending=log.payload["ending"],
            choices=log.choices,
        ),
    )


class MongoSessionStore:
    def __init__(
        self, database: AsyncDatabase, chapters: Mapping[str, ChapterConfig] = CHAPTERS,
        *, scene_images_enabled: bool = False,
        style_available: Callable[[ImageStyleId], bool] | None = None,
    ) -> None:
        self._chapters = chapters
        self._chapter_documents = database[COLLECTION_CHAPTERS]
        self._playthroughs = database[COLLECTION_PLAYTHROUGHS]
        self._play_logs = database[COLLECTION_PLAY_LOGS]
        self._clear_endings = database[COLLECTION_CLEAR_ENDINGS]
        self._scene_images_enabled = scene_images_enabled
        self._style_available = style_available

    @property
    def scene_images_enabled(self) -> bool:
        return self._scene_images_enabled

    async def read_image_style(self, chapter_id: str) -> ChapterImageStyleSelection:
        row = await self._chapter_documents.find_one(
            {"chapter_id": chapter_id}, {"_id": 0, "image_style_id": 1},
        )
        if row is None:
            return Unregistered()
        if "image_style_id" not in row:
            return Invalid("missing")
        try:
            return Valid(ImageStyleId(row["image_style_id"]))
        except ValueError:
            return Invalid("malformed")

    async def create(
        self, chapter: ChapterConfig, opening: Opening | None = None, user_id: str = "anonymous",
        *, image_style_id: ImageStyleId | None = None,
    ) -> GameSession:
        session = GameSession(token_urlsafe(32), chapter, opening)
        now = datetime.now(UTC)
        image_state = None
        if user_id != "anonymous":
            appearance = freeze_appearance(session)
            opening_response = session.opening_response()
            job = Playthrough.confirm_scene(
                session, 1, session.scene_id, opening_response.narrative,
                appearance, self._scene_images_enabled, image_style_id,
            )
            image_state = PlaythroughSceneImagesDocument(
                appearance=appearance,
                current_entry_turn=1,
                next_work_at=now if job.status == "queued" else None,
                jobs={"1": job},
                **({"image_style_id": image_style_id} if image_style_id is not None else {}),
            )
        playthrough = PlaythroughDocument(
            playthrough_id=session.session_id,
            user_id=user_id,
            chapter_id=chapter.chapter_id,
            status="active",
            started_at=now,
            updated_at=now,
            state=_session_state(session),
            scene_images=image_state,
        )
        await self._playthroughs.insert_one(playthrough.model_dump())
        return session

    @asynccontextmanager
    async def locked(
        self, session_id: str, *, owner_id: str | None = None, enforce_owner: bool = False
    ) -> AsyncIterator[GameSession]:
        async with _session_lock(session_id):
            row = await self._playthroughs.find_one({"playthrough_id": session_id})
            if row is None or (
                enforce_owner and row["user_id"] != "anonymous" and row["user_id"] != owner_id
            ):
                raise SessionNotFound
            playthrough = PlaythroughDocument.model_validate(row)
            session = await self._restore(playthrough)
            previous_turn = session.turn

            yield session

            if session.turn > previous_turn:
                records = [
                    record for record in session.recent_history
                    if record.turn > previous_turn
                ]
                if len(records) != session.turn - previous_turn:
                    raise ValueError("The session no longer holds every new turn record")
                await self._save_turns(session, previous_turn, records, playthrough)

    async def _restore(self, playthrough: PlaythroughDocument) -> GameSession:
        session = GameSession(
            playthrough.playthrough_id,
            self._chapters[playthrough.chapter_id],
        )
        session.turn = playthrough.state["turn"]
        session.stats = _restore_stats(playthrough.state)
        first_scene = playthrough.state.get("opening")
        session.first_scene = None
        session.persona = TypeAdapter(Persona).validate_python(playthrough.state.get("persona", []))
        if first_scene is not None:
            model = StartResponse if "report" in first_scene else RecordedStart
            session.first_scene = model.model_validate({
                **first_scene, "persona": session.persona
            })
        session.scene_id = playthrough.state["scene_id"]
        if playthrough.scene_images is not None:
            session.scene_entry_turn = playthrough.scene_images.current_entry_turn
        session.ending = playthrough.state["ending"]
        logs = await (
            self._play_logs.find(
                {
                    "playthrough_id": session.session_id,
                    "turn_number": {"$gte": 2, "$lte": session.turn},
                }
            )
            .sort("turn_number", ASCENDING)
            .limit(19)
            .to_list()
        )
        records = [_turn_record(PlayLogDocument.model_validate(log)) for log in logs]
        opening = session.first_scene.report if isinstance(session.first_scene, StartResponse) else None
        session.restore_reports(opening, [
            ReportRecord(
                record.turn, record.response.tendency,
                record.response.report if isinstance(record.response, TurnResponse) else None,
            )
            for record in records
        ])
        session.recent_history.extend(records[-4:])
        return session

    async def _save_turns(
        self, session: GameSession, previous_turn: int, records: Sequence[TurnRecord],
        playthrough: PlaythroughDocument,
    ) -> None:
        now = datetime.now(UTC)
        state = _session_state(session)
        logs = [
            {"_id": ObjectId(), **_play_log(record, now).model_dump()}
            for record in records
        ]
        changes: dict[str, Any] = {"state": state, "updated_at": now}
        image_state = playthrough.scene_images
        entry = None
        new_jobs = False
        if image_state is not None:
            entry = image_state.current_entry_turn
            raw_style_id = (
                image_state.image_style_id if "image_style_id" in image_state.model_fields_set
                else session.chapter.image_style_id
            )
            style_id = ImageStyleId.parse(raw_style_id)
            enabled = self._scene_images_enabled and style_id is not None and (
                self._style_available is None or self._style_available(style_id)
            )
            last_scene = playthrough.state["scene_id"]
            for record in records:
                scene = record.response.scene_id
                if scene != last_scene:
                    entry = record.turn
                    job = Playthrough.confirm_scene(
                        session, entry, scene, record.response.narrative,
                        image_state.appearance, enabled, style_id if enabled else None,
                    )
                    changes[f"scene_images.jobs.{entry}"] = job.model_dump()
                    new_jobs = new_jobs or job.status == "queued"
                last_scene = scene
            changes["scene_images.current_entry_turn"] = entry
        owner = playthrough.user_id if playthrough.user_id != "anonymous" else None
        ending = self._ending_document(session, now, owner, entry)
        if ending is not None:
            changes.update(status="completed", finished_at=now)

        pending_ending_id = None
        state_write_uncertain = False
        try:
            await self._play_logs.insert_many(logs)
            if ending is not None:
                pending_ending_id = ending["_id"]
                await self._clear_endings.insert_one(ending)

            # Advance the committed turn only after both dependent writes succeed.
            state_write_uncertain = True
            result = await self._playthroughs.update_one(
                {"playthrough_id": session.session_id, "state.turn": previous_turn},
                make_scene_update(changes, now) if new_jobs else {"$set": changes},
            )
            state_write_uncertain = False
            if result.matched_count != 1:
                raise RuntimeError("The stored session changed while saving the turn")
        except (Exception, CancelledError) as error:
            if state_write_uncertain:
                try:
                    committed = await self._playthroughs.find_one(
                        {
                            "playthrough_id": session.session_id,
                            "state.turn": {"$gte": session.turn},
                        },
                        {"_id": 1},
                    )
                except Exception as read_error:
                    error.add_note(f"Could not confirm the saved turn: {read_error}")
                    raise error from read_error
                if committed is not None:
                    # The state update reached MongoDB even though the caller lost
                    # its acknowledgment. Preserve the logs for that saved state.
                    raise
            await self._remove_pending_writes(
                [log["_id"] for log in logs], pending_ending_id, error
            )
            raise

    @staticmethod
    def _ending_document(
        session: GameSession, cleared_at: datetime,
        user_id: str | None = None, entry_turn: int | None = None,
    ) -> dict[str, Any] | None:
        if session.ending is None:
            return None
        document = ClearEndingDocument(
            playthrough_id=session.session_id,
            chapter_id=session.chapter.chapter_id,
            ending_code=session.ending,
            # The domain only supplies an ending code at this point.
            ending_title=session.ending,
            final_stats=_session_state(session),
            real_history_diff="",
            cleared_at=cleared_at,
            user_id=user_id,
            ending_scene_entry_turn=entry_turn,
        )
        return {"_id": ObjectId(), **document.model_dump()}

    async def _remove_pending_writes(
        self, log_ids: list[ObjectId], ending_id: ObjectId | None, error: BaseException
    ) -> None:
        # Each generated ID belongs to this attempt, including writes whose
        # acknowledgments may have been lost.
        try:
            await self._play_logs.delete_many({"_id": {"$in": log_ids}})
        except Exception as cleanup_error:
            error.add_note(f"Could not remove pending turn logs: {cleanup_error}")
        if ending_id is not None:
            try:
                await self._clear_endings.delete_one({"_id": ending_id})
            except Exception as cleanup_error:
                error.add_note(f"Could not remove the pending ending: {cleanup_error}")
