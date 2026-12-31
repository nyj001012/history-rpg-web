import asyncio
import logging
from asyncio import AbstractEventLoop, CancelledError, Lock, get_running_loop
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Any
from weakref import WeakKeyDictionary, WeakValueDictionary

from bson import BSON, ObjectId
from pydantic import TypeAdapter
from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase

from ..application.historical_sources import source_stage
from ..domain.chapter.config import ChapterConfig
from ..domain.chapter.constants import CHAPTERS
from ..domain.chapter.story_arc import NarrativeStage
from ..domain.chapter.image_style import ChapterImageStyleSelection, ImageStyleId, Invalid, Unregistered, Valid
from ..domain.documents import (
    COLLECTION_CHAPTERS,
    COLLECTION_CLEAR_ENDINGS,
    COLLECTION_PLAY_LOGS,
    COLLECTION_PLAYTHROUGHS,
    COLLECTION_SCENE_IMAGES,
    ClearEndingDocument,
    PlayLogDocument,
    PlaythroughDocument,
)
from ..domain.documents.progress_saves import ProgressSnapshotDocument
from ..domain.documents.scene_images import PlaythroughSceneImagesDocument
from ..domain.session.exceptions import SessionNotFound
from ..domain.session.game_session import GameSession, ReportRecord, TurnRecord
from ..domain.session.snapshot import SessionSnapshot, StageSummary
from ..domain.session.scene_images import Playthrough, freeze_appearance
from ..schemas.persona import Opening, Persona, PlayerStats
from ..schemas.responses import EndingDetail, GameTurn, RecordedStart, RecordedTurn, StartResponse
from .historical_source_store import HistoricalSourceStore, turn_sources
from .mongodb import MAX_BSON_DOCUMENT_BYTES
from .progress_save_store import MongoProgressSaveStore
from .scene_image_store import make_scene_update, rewind_scene_images


_LOGGER = logging.getLogger(__name__)


class TurnRewound(Exception):
    pass


class _MongoSnapshot(SessionSnapshot):
    rewind_operation: str | None
    image_stage: NarrativeStage | None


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
    state = {
        "turn": session.turn,
        "max_turn": session.max_turn,
        "persona": [item.model_dump() for item in session.persona],
        "stats": session.stats.model_dump(),
        **({"opening": session.first_scene.model_dump(
               exclude={"persona", "scene_entry_turn", "scene_image"},
           )}
           if session.first_scene is not None else {}),
        "current_trust": session.current_trust,
        "scene_id": session.scene_id,
        "scene_entry_turn": session.scene_entry_turn,
        "image_stage": session.image_stage,
        "ending": session.ending,
    }
    if session.ending_detail is not None:
        state["ending_detail"] = session.ending_detail.model_dump()
    return state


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
        scene_entry_turn=record.scene_entry_turn,
        choices=response.choices,
        payload=response.model_dump(include={"current_trust", "ending", "persona", "stats", "report", "max_turn"}),
        created_at=created_at,
    )


def _turn_record(log: PlayLogDocument) -> TurnRecord:
    model = GameTurn if "report" in log.payload else RecordedTurn
    return TurnRecord(
        turn=log.turn_number,
        player_input=log.player_input,
        scene_entry_turn=log.scene_entry_turn,
        response=model(
            **(
                {"report": log.payload["report"], **({"max_turn": log.payload["max_turn"]} if "max_turn" in log.payload else {})}
                if "report" in log.payload
                else {}
            ),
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
        enable_progress_saves: bool = False,
    ) -> None:
        self._chapters = chapters
        self._chapter_documents = database[COLLECTION_CHAPTERS]
        self._playthroughs = database[COLLECTION_PLAYTHROUGHS]
        self._play_logs = database[COLLECTION_PLAY_LOGS]
        self._clear_endings = database[COLLECTION_CLEAR_ENDINGS]
        self._scene_images_enabled = scene_images_enabled
        self._style_available = style_available
        self._progress = MongoProgressSaveStore(database) if enable_progress_saves else None
        self._images = database[COLLECTION_SCENE_IMAGES]
        self._historical_sources = HistoricalSourceStore(database)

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
        run_order = (
            await self._progress.allocate_run_order(user_id, chapter.chapter_id)
            if self._progress is not None and user_id != "anonymous" else None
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
            run_order=run_order,
        )
        document = playthrough.model_dump()
        for field in ("run_order", "saved_turn"):
            if document[field] is None:
                del document[field]
        if self._progress is None:
            document.pop("turn_history")
        else:
            document["turn_history"] = []
        await self._playthroughs.insert_one(document)
        return session

    @asynccontextmanager
    async def locked(
        self, session_id: str, *, owner_id: str | None = None, enforce_owner: bool = False,
        owned_only: bool = False,
    ) -> AsyncIterator[GameSession]:
        async with _session_lock(session_id):
            row = await self._playthroughs.find_one({"playthrough_id": session_id})
            if row is None or (
                enforce_owner and row["user_id"] != "anonymous" and row["user_id"] != owner_id
            ) or (
                owned_only and (not owner_id or row["user_id"] != owner_id or owner_id == "anonymous")
            ):
                raise SessionNotFound
            if self._progress is not None and row["user_id"] != "anonymous" and await self._progress.recover_turn(
                row["user_id"], row["chapter_id"], session_id,
            ):
                row = await self._playthroughs.find_one({"playthrough_id": session_id})
            playthrough = PlaythroughDocument.model_validate(row)
            session = await self._restore(playthrough)
            session.rewind_operation = row.get("rewind_operation")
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

    async def read_snapshot(self, session: GameSession, owner_id: str | None) -> SessionSnapshot:
        if owner_id is None:
            raise SessionNotFound
        row = await self._playthroughs.find_one({"playthrough_id": session.session_id, "user_id": owner_id})
        if row is None:
            raise SessionNotFound
        if (
            row["state"]["turn"] != session.turn or row["chapter_id"] != session.chapter.chapter_id
            or row.get("rewind_operation") != session.rewind_operation
        ):
            raise ValueError("저장할 회차의 확정 상태가 다릅니다.")
        return await self._take_snapshot_from_playthrough(row)

    async def _take_snapshot_from_playthrough(self, row: Mapping[str, Any]) -> SessionSnapshot:
        playthrough = PlaythroughDocument.model_validate(row)
        records = await self._read_turn_records(playthrough)
        session = self._restore_session(playthrough, records)
        image_ids = await self._read_snapshot_image_ids(row, playthrough.user_id)
        existing_entries = sorted(
            job.key.entry_turn for job in playthrough.scene_images.jobs.values()
        ) if playthrough.scene_images is not None else []
        snapshot = session.snapshot(
            session.turn, records, image_ids, existing_image_entries=existing_entries,
        )
        return _MongoSnapshot(
            **snapshot.model_dump(), rewind_operation=row.get("rewind_operation"),
            image_stage=session.image_stage,
        )

    async def resume_saved_game(self, owner_id: str, chapter_id: str) -> tuple[GameSession, list[TurnRecord]] | None:
        if self._progress is None or owner_id == "anonymous":
            return None
        for _ in range(3):
            version, slot = await self._progress.read_resume_slot(owner_id, chapter_id)
            if slot is None:
                return None
            key = {"user_id": owner_id, "chapter_id": chapter_id, "playthrough_id": slot["playthrough_id"]}
            row = await self._playthroughs.find_one(key)
            if row is None:
                raise ValueError("저장한 회차를 찾을 수 없습니다.")
            if row["status"] != "active" or await self._clear_endings.find_one(key, {"_id": 1}):
                return None
            session, records, logs = await self._restore_resume_checkpoint(row, slot)
            operation = token_urlsafe(24)
            match = {**key, "status": "active", "state.turn": row["state"]["turn"],
                     "rewind_operation": row.get("rewind_operation", {"$exists": False})}
            update = self._rewind_update(row, session, logs, operation)
            if await self._progress.rewind_playthrough(owner_id, chapter_id, version, match, update, operation):
                return session, records
        raise ValueError("진행 저장이 불러오는 동안 변경되었습니다.")

    async def _restore_resume_checkpoint(
        self, row: dict[str, Any], slot: dict[str, Any],
    ) -> tuple[GameSession, list[TurnRecord], list[PlayLogDocument]]:
        snapshot = ProgressSnapshotDocument.model_validate(slot["snapshot"])
        if slot["turn"] != snapshot.turn or snapshot.turn > row["state"]["turn"]:
            raise ValueError("저장 턴과 스냅샷이 일치하지 않습니다.")
        if row["state"].get("ending") is not None:
            raise ValueError("진행 중 회차에 엔딩 상태가 있습니다.")
        if not snapshot.history:
            raise ValueError("저장한 진행 이력이 비어 있습니다.")
        embedded = row.get("turn_history")
        playthrough = PlaythroughDocument.model_validate({
            **row,
            "state": {
                **row["state"],
                "turn": snapshot.turn,
                "scene_id": snapshot.scene_id,
                "scene_entry_turn": snapshot.history[-1].scene_entry_turn,
                "image_stage": None,
                "stats": snapshot.stats.model_dump(),
                "current_trust": snapshot.current_trust,
                "persona": snapshot.persona,
                "ending": None,
            },
            "scene_images": None,
            "turn_history": (
                [log for log in embedded if log["turn_number"] <= snapshot.turn]
                if embedded is not None else None
            ),
        })
        logs = await self._read_confirmed_logs(playthrough)
        records = [_turn_record(log) for log in logs]
        session = self._restore_session(playthrough, records)
        session.restore_checkpoint(SessionSnapshot.model_validate(snapshot.model_dump()), records)
        session.image_stage = await self._checkpoint_image_stage(session, row, slot)
        return session, records, logs

    async def _checkpoint_image_stage(
        self, session: GameSession, row: dict[str, Any], slot: dict[str, Any],
    ) -> NarrativeStage | None:
        if "image_stage" in slot:
            return TypeAdapter(NarrativeStage | None).validate_python(slot["image_stage"])
        if session.turn == row["state"]["turn"] and "image_stage" in row["state"]:
            return TypeAdapter(NarrativeStage | None).validate_python(row["state"]["image_stage"])
        if session.turn == 1:
            return GameSession(session.session_id, session.chapter).image_stage
        source_turn = session.turn if session.uses_revolution_pacing else session.turn - 1
        window = await turn_sources(self._historical_sources, session.chapter, source_turn, max_turn=session.max_turn)
        return source_stage(window.focus) if window.focus is not None else None

    @staticmethod
    def _rewind_update(
        row: dict[str, Any], session: GameSession, logs: Sequence[PlayLogDocument], operation: str,
    ) -> list[dict]:
        now = datetime.now(UTC)
        changes = {
            "state": _session_state(session),
            "stage_summaries": [summary.model_dump() for summary in session.stage_summaries],
            "turn_history": [log.model_dump() for log in logs],
            "rewind_operation": operation,
            "last_save_turn_operation": operation,
            "committed_turn_operations": {
                number: marker for number, marker in row.get("committed_turn_operations", {}).items()
                if int(number) <= session.turn
            },
            "updated_at": now,
        }
        update = [{"$set": {field: {"$literal": value} for field, value in changes.items()}}]
        if row.get("scene_images") is not None:
            update.extend(rewind_scene_images(session.turn, session.scene_entry_turn, now))
        return update

    async def _read_snapshot_image_ids(
        self, row: Mapping[str, Any], owner_id: str,
    ) -> dict[int, str]:
        jobs = (row.get("scene_images") or {}).get("jobs", {})
        candidates = {
            int(entry): job["image_id"] for entry, job in jobs.items()
            if job.get("status") == "ready" and job.get("image_id")
        }
        if not candidates:
            return {}
        images = await self._images.find(
            {"owner_id": owner_id, "id": {"$in": list(candidates.values())}}, {"id": 1},
        ).to_list()
        available_ids = {image["id"] for image in images}
        return {entry: image_id for entry, image_id in candidates.items() if image_id in available_ids}

    async def save_if_current(self, owner_id: str, snapshot: SessionSnapshot) -> str:
        assert self._progress is not None
        document = ProgressSnapshotDocument.model_validate(snapshot.model_dump())
        if isinstance(snapshot, _MongoSnapshot):
            return await self._progress.save_if_current(
                owner_id, document, rewind_operation=snapshot.rewind_operation, image_stage=snapshot.image_stage,
            )
        return await self._progress.save_if_current(owner_id, document)

    async def archive_once(self, owner_id: str, snapshot: SessionSnapshot) -> None:
        assert self._progress is not None
        row = await self._playthroughs.find_one({
            "playthrough_id": snapshot.session_id, "user_id": owner_id,
            "status": "completed", "state.turn": snapshot.turn,
        })
        if row is None:
            raise SessionNotFound
        if "pending_ending_archive" not in row:
            if await self._clear_endings.find_one({
                "playthrough_id": snapshot.session_id, "user_id": owner_id, "snapshot": {"$type": "object"},
            }, {"_id": 1}):
                return
            raise ValueError("보관 대기 중인 엔딩이 없습니다.")
        if row.get("ending_archive_intent") is None:
            document = ProgressSnapshotDocument.model_validate(snapshot.model_dump())
            await self._playthroughs.update_one(
                {"_id": row["_id"], "pending_ending_archive": snapshot.turn,
                 "ending_archive_intent": {"$exists": False}},
                {"$set": {"ending_archive_intent": document.model_dump()}},
            )
            row = await self._playthroughs.find_one({"_id": row["_id"]})
            if "pending_ending_archive" not in row:
                return
        document = self._read_ending_archive_intent(row)
        final_state = dict(row["state"])
        ending_detail = final_state.pop("ending_detail", None)
        ending = ClearEndingDocument(
            playthrough_id=document.session_id, chapter_id=document.chapter_id,
            ending_code=document.ending,
            final_stats=final_state, cleared_at=row["finished_at"],
            user_id=owner_id, ending_scene_entry_turn=document.history[-1].scene_entry_turn,
            snapshot=document,
            **(ending_detail or {"ending_title": document.ending}),
        )
        exclude = {"snapshot": {"stage_summaries"}} if "stage_summaries" not in document.model_fields_set else None
        await self._progress.archive_once(ending.model_dump(exclude=exclude))

    async def delete_for_archived_run(self, owner_id: str, snapshot: SessionSnapshot) -> None:
        assert self._progress is not None
        await self._progress.delete_for_archived_run(owner_id, snapshot.chapter_id, snapshot.session_id)
        await self._playthroughs.update_one(
            {"playthrough_id": snapshot.session_id, "user_id": owner_id, "pending_ending_archive": snapshot.turn},
            {"$unset": {"pending_ending_archive": "", "ending_archive_intent": "", "ending_archive_retry_at": ""}},
        )

    async def retry_ending_archives(self) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await self.recover_pending_endings(datetime.now(UTC) - timedelta(seconds=5))
            except Exception:
                _LOGGER.warning("엔딩 보관 대기 목록 조회 실패")

    async def recover_pending_endings(self, cutoff: datetime) -> None:
        rows = await self._playthroughs.find({
            "pending_ending_archive": {"$exists": True},
            "finished_at": {"$lte": cutoff},
        }).sort("ending_archive_retry_at", ASCENDING).limit(20).to_list()
        for row in rows:
            try:
                await self._playthroughs.update_one(
                    {"_id": row["_id"], "pending_ending_archive": row["pending_ending_archive"]},
                    {"$set": {"ending_archive_retry_at": datetime.now(UTC)}},
                )
                await self._recover_ending_archive(row)
            except Exception:
                _LOGGER.warning("엔딩 보관 재처리 실패")

    async def _recover_ending_archive(self, row: Mapping[str, Any]) -> None:
        snapshot_data = row.get("ending_archive_intent")
        if snapshot_data is None:
            snapshot = await self._take_snapshot_from_playthrough(row)
        else:
            document = self._read_ending_archive_intent(row)
            snapshot = SessionSnapshot.model_validate(document.model_dump())
        owner_id = row["user_id"]
        await self.archive_once(owner_id, snapshot)
        await self.delete_for_archived_run(owner_id, snapshot)

    @staticmethod
    def _read_ending_archive_intent(row: Mapping[str, Any]) -> ProgressSnapshotDocument:
        document = ProgressSnapshotDocument.model_validate(row["ending_archive_intent"])
        if not document.is_ended or document.ending is None or document.ending != row["state"]["ending"]:
            raise ValueError("엔딩 보관 기록의 종료 상태가 확정 상태와 다릅니다.")
        if (
            document.session_id != row["playthrough_id"]
            or document.chapter_id != row["chapter_id"]
            or document.turn != row["state"]["turn"]
            or document.turn != row["pending_ending_archive"]
        ):
            raise ValueError("엔딩 보관 기록의 회차, 챕터 또는 확정 턴이 다릅니다.")
        if len(document.history) != document.turn or any(
            entry.turn != turn for turn, entry in enumerate(document.history, start=1)
        ):
            raise ValueError("엔딩 보관 기록의 확정 이력이 연속되지 않습니다.")
        return document

    async def _read_confirmed_logs(self, playthrough: PlaythroughDocument) -> list[PlayLogDocument]:
        if playthrough.turn_history is not None:
            return playthrough.turn_history
        rows = await self._play_logs.find({
            "playthrough_id": playthrough.playthrough_id,
            "turn_number": {"$gte": 2, "$lte": playthrough.state["turn"]},
        }).sort("turn_number", ASCENDING).to_list()
        logs = [PlayLogDocument.model_validate(row) for row in rows]
        if any(log.chapter_id != playthrough.chapter_id for log in logs):
            raise ValueError("저장할 로그의 챕터가 다릅니다.")
        return logs

    async def _read_turn_records(self, playthrough: PlaythroughDocument) -> list[TurnRecord]:
        return [_turn_record(log) for log in await self._read_confirmed_logs(playthrough)]

    async def _restore(self, playthrough: PlaythroughDocument) -> GameSession:
        records = await self._read_turn_records(playthrough)
        return self._restore_session(playthrough, records)

    def _restore_session(
        self, playthrough: PlaythroughDocument, records: Sequence[TurnRecord],
    ) -> GameSession:
        session = GameSession(
            playthrough.playthrough_id,
            self._chapters[playthrough.chapter_id],
        )
        session.max_turn = playthrough.state.get("max_turn", 20)
        session.turn = playthrough.state["turn"]
        session.stats = _restore_stats(playthrough.state)
        first_scene = playthrough.state.get("opening")
        session.first_scene = None
        session.persona = TypeAdapter(Persona).validate_python(playthrough.state.get("persona", []))
        if first_scene is not None:
            model = StartResponse if "report" in first_scene else RecordedStart
            session.first_scene = model.model_validate({
                **first_scene, "persona": session.persona,
                **({"max_turn": session.max_turn} if model is StartResponse else {}),
            })
        session.scene_id = playthrough.state["scene_id"]
        if "scene_entry_turn" in playthrough.state:
            session.scene_entry_turn = playthrough.state["scene_entry_turn"]
        elif playthrough.scene_images is not None:
            session.scene_entry_turn = playthrough.scene_images.current_entry_turn
        if session.turn > 1 or "image_stage" in playthrough.state:
            session.image_stage = TypeAdapter(NarrativeStage | None).validate_python(
                playthrough.state.get("image_stage"),
            )
        session.ending = playthrough.state["ending"]
        if (detail := playthrough.state.get("ending_detail")) is not None:
            session.ending_detail = EndingDetail.model_validate(detail)
        session.stage_summaries = [
            StageSummary.model_validate(summary, from_attributes=True)
            for summary in playthrough.stage_summaries
        ]
        opening = session.first_scene.report if isinstance(session.first_scene, StartResponse) else None
        session.restore_reports(opening, [
            ReportRecord(
                record.turn, record.response.tendency,
                record.response.report if isinstance(record.response, GameTurn) else None,
            )
            for record in records
        ])
        session.confirmed_history.extend(records)
        session.recent_history.extend(records)
        return session

    async def _save_turns(
        self, session: GameSession, previous_turn: int, records: Sequence[TurnRecord],
        playthrough: PlaythroughDocument,
    ) -> None:
        now = datetime.now(UTC)
        state = _session_state(session)
        logs = [_play_log(record, now).model_dump() for record in records]
        changes: dict[str, Any] = {
            "state": state,
            "stage_summaries": [summary.model_dump() for summary in session.stage_summaries],
            "updated_at": now,
        }
        entry, new_jobs = self._prepare_scene_image_jobs(session, records, playthrough, changes)
        owner = playthrough.user_id if playthrough.user_id != "anonymous" else None
        ending = self._prepare_turn_ending(session, now, owner, entry, changes)
        match = self._turn_commit_filter(session.session_id, previous_turn)

        if self._progress is not None:
            match["rewind_operation"] = session.rewind_operation or {"$exists": False}
            await self._save_embedded_turns(playthrough, match, changes, logs, now, new_jobs, owner)
            return

        await self._save_turns_with_logs(session, logs, ending, match, changes, now, new_jobs)

    async def _save_embedded_turns(
        self, playthrough: PlaythroughDocument, match: dict[str, Any], changes: dict[str, Any],
        logs: list[dict[str, Any]], now: datetime, new_jobs: bool, owner: str | None,
    ) -> None:
        history = await self._read_confirmed_logs(playthrough)
        if [log.turn_number for log in history] != list(range(2, match["state.turn"] + 1)):
            raise ValueError("기존 확정 턴 이력이 연속되지 않습니다.")
        changes["turn_history"] = [log.model_dump() for log in history] + logs
        await self._commit_embedded_turn(playthrough, match, changes, now, new_jobs, owner)

    def _prepare_turn_ending(
        self, session: GameSession, now: datetime, owner: str | None,
        entry_turn: int | None, changes: dict[str, Any],
    ) -> dict[str, Any] | None:
        ending = self._ending_document(session, now, owner, entry_turn)
        if ending is not None:
            changes.update(status="completed", finished_at=now)
            if self._progress is not None and owner is not None:
                changes["pending_ending_archive"] = session.turn
        return ending

    @staticmethod
    def _turn_commit_filter(session_id: str, previous_turn: int) -> dict[str, Any]:
        return {"playthrough_id": session_id, "state.turn": previous_turn}

    def _prepare_scene_image_jobs(
        self, session: GameSession, records: Sequence[TurnRecord],
        playthrough: PlaythroughDocument, changes: dict[str, Any],
    ) -> tuple[int | None, bool]:
        image_state = playthrough.scene_images
        if image_state is None:
            return None, False

        entry = session.scene_entry_turn
        changes["scene_images.current_entry_turn"] = entry
        new_entries = [record for record in records if record.scene_entry_turn == record.turn]
        if not new_entries:
            return entry, False

        raw_style_id = (
            image_state.image_style_id if "image_style_id" in image_state.model_fields_set
            else session.chapter.image_style_id
        )
        style_id = ImageStyleId.parse(raw_style_id)
        enabled = self._scene_images_enabled and style_id is not None and (
            self._style_available is None or self._style_available(style_id)
        )
        for record in new_entries:
            job = Playthrough.confirm_scene(
                session, record.turn, record.response.scene_id, record.response.narrative,
                image_state.appearance, enabled, style_id if enabled else None,
            )
            changes[f"scene_images.jobs.{record.turn}"] = job.model_dump()
        return entry, enabled

    async def _save_turns_with_logs(
        self, session: GameSession, logs: list[dict[str, Any]], ending: dict[str, Any] | None,
        match: dict[str, Any], changes: dict[str, Any], now: datetime, new_jobs: bool,
    ) -> None:
        logs = [{"_id": ObjectId(), **log} for log in logs]
        pending_ending_id = None
        state_write_uncertain = False
        try:
            await self._play_logs.insert_many(logs)
            if ending is not None:
                pending_ending_id = ending["_id"]
                await self._clear_endings.insert_one(ending)

            state_write_uncertain = True
            update = make_scene_update(changes, now) if new_jobs else {"$set": changes}
            committed = bool((await self._playthroughs.update_one(match, update)).matched_count)
            state_write_uncertain = False
            if not committed:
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

    async def _commit_embedded_turn(
        self, playthrough: PlaythroughDocument, match: dict[str, Any], changes: dict[str, Any],
        now: datetime, new_jobs: bool, owner: str | None,
    ) -> None:
        candidate = playthrough.model_dump()
        for name, value in changes.items():
            parent = candidate
            parts = name.split(".")
            for part in parts[:-1]:
                parent = parent[part]
            parent[parts[-1]] = value
        if len(BSON.encode(candidate)) >= MAX_BSON_DOCUMENT_BYTES:
            raise ValueError("회차 이력이 MongoDB 문서 크기 제한을 초과합니다.")
        update = make_scene_update(changes, now) if new_jobs else {"$set": changes}
        if owner is None:
            committed = bool((await self._playthroughs.update_one(match, update)).matched_count)
        else:
            assert self._progress is not None
            committed = await self._progress.commit_turn(owner, playthrough.chapter_id, match, update)
        if not committed:
            raise TurnRewound

    @staticmethod
    def _ending_document(
        session: GameSession, cleared_at: datetime,
        user_id: str | None = None, entry_turn: int | None = None,
    ) -> dict[str, Any] | None:
        if session.ending is None:
            return None
        final_state = _session_state(session)
        ending_detail = final_state.pop("ending_detail", None)
        document = ClearEndingDocument(
            playthrough_id=session.session_id,
            chapter_id=session.chapter.chapter_id,
            ending_code=session.ending,
            final_stats=final_state,
            cleared_at=cleared_at,
            user_id=user_id,
            ending_scene_entry_turn=entry_turn,
            **(ending_detail or {"ending_title": session.ending}),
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
