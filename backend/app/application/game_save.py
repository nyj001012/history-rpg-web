from collections.abc import Awaitable, Callable
from typing import Protocol

from ..domain.documents.progress_saves import ProgressSnapshotDocument
from ..domain.session.exceptions import SessionNotFound
from ..domain.session.game_session import GameSession
from ..schemas.game_save import (
    AutomaticSaved, AutomaticSaveFailed, EndingArchived, EndingArchiveFailed,
    SaveNotAttempted, TurnSaveOutcome,
)


class ProgressStore(Protocol):
    async def read_snapshot(self, session: GameSession, owner_id: str | None) -> ProgressSnapshotDocument: ...
    async def save_if_current(self, owner_id: str, snapshot: ProgressSnapshotDocument) -> str: ...
    async def archive_once(self, owner_id: str, snapshot: ProgressSnapshotDocument) -> None: ...
    async def delete_for_archived_run(self, owner_id: str, snapshot: ProgressSnapshotDocument) -> None: ...


async def save_confirmed_turn(
    store: ProgressStore, owner_id: str, session: GameSession, turn: int,
) -> str:
    if session.ending is not None:
        return "session_ended"
    if session.turn != turn:
        return "turn_mismatch"
    try:
        snapshot = await store.read_snapshot(session, owner_id)
        return await store.save_if_current(owner_id, snapshot)
    except SessionNotFound:
        return "session_not_found"
    except Exception:
        return "save_failed"


async def after_turn_confirmed(
    store: ProgressStore, owner_id: str | None, session: GameSession,
    previous_turn: int, previous_scene: int,
    read_part_order: Callable[[str], Awaitable[tuple[str, ...]]] | None,
) -> TurnSaveOutcome:
    if session.ending is not None:
        try:
            snapshot = await store.read_snapshot(session, owner_id)
        except Exception:
            return EndingArchiveFailed(stage="snapshot")
        if owner_id is None:
            return EndingArchiveFailed(stage="snapshot")
        try:
            await store.archive_once(owner_id, snapshot)
        except Exception:
            return EndingArchiveFailed(stage="archive")
        try:
            await store.delete_for_archived_run(owner_id, snapshot)
        except Exception:
            return EndingArchiveFailed(stage="cleanup")
        return EndingArchived()

    if read_part_order is None or previous_scene == session.scene_id:
        return SaveNotAttempted()
    try:
        order = await read_part_order(session.chapter.chapter_id)
    except Exception:
        return AutomaticSaveFailed(stage="part_detection")
    if not session.ends_part(previous_turn, previous_scene, order):
        return SaveNotAttempted()
    try:
        snapshot = await store.read_snapshot(session, owner_id)
    except Exception:
        return AutomaticSaveFailed(stage="snapshot")
    if owner_id is None:
        return AutomaticSaveFailed(stage="snapshot")
    try:
        if await store.save_if_current(owner_id, snapshot) == "saved":
            return AutomaticSaved()
    except Exception:
        return AutomaticSaveFailed(stage="write")
    return AutomaticSaveFailed(stage="write")
