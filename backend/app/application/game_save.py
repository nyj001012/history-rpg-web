from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Protocol

from ..domain.session.exceptions import SessionNotFound
from ..domain.session.game_session import GameSession
from ..domain.session.snapshot import SessionSnapshot

class SaveResultCode(Enum):
    NOT_ATTEMPTED = "not_attempted"
    AUTOMATIC_SAVED = "automatic_saved"
    AUTOMATIC_PART_DETECTION_FAILED = "automatic_part_detection_failed"
    AUTOMATIC_SNAPSHOT_FAILED = "automatic_snapshot_failed"
    AUTOMATIC_WRITE_FAILED = "automatic_write_failed"
    ENDING_ARCHIVED = "ending_archived"
    ENDING_SNAPSHOT_FAILED = "ending_snapshot_failed"
    ENDING_ARCHIVE_FAILED = "ending_archive_failed"
    ENDING_CLEANUP_FAILED = "ending_cleanup_failed"


class ProgressStore(Protocol):
    async def read_snapshot(self, session: GameSession, owner_id: str | None) -> SessionSnapshot: ...
    async def save_if_current(self, owner_id: str, snapshot: SessionSnapshot) -> str: ...
    async def archive_once(self, owner_id: str, snapshot: SessionSnapshot) -> None: ...
    async def delete_for_archived_run(self, owner_id: str, snapshot: SessionSnapshot) -> None: ...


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
) -> SaveResultCode:
    if session.ending is not None:
        return await _archive_ending(store, owner_id, session)
    return await _save_automatic(store, owner_id, session, previous_turn, previous_scene, read_part_order)


async def _archive_ending(store: ProgressStore, owner_id: str | None, session: GameSession) -> SaveResultCode:
    try:
        snapshot = await store.read_snapshot(session, owner_id)
    except Exception:
        return SaveResultCode.ENDING_SNAPSHOT_FAILED
    if owner_id is None:
        return SaveResultCode.ENDING_SNAPSHOT_FAILED
    try:
        await store.archive_once(owner_id, snapshot)
    except Exception:
        return SaveResultCode.ENDING_ARCHIVE_FAILED
    try:
        await store.delete_for_archived_run(owner_id, snapshot)
    except Exception:
        return SaveResultCode.ENDING_CLEANUP_FAILED
    return SaveResultCode.ENDING_ARCHIVED


async def _save_automatic(
    store: ProgressStore, owner_id: str | None, session: GameSession,
    previous_turn: int, previous_scene: int,
    read_part_order: Callable[[str], Awaitable[tuple[str, ...]]] | None,
) -> SaveResultCode:
    decision = await _detect_part_transition(session, previous_turn, previous_scene, read_part_order)
    if decision is not None:
        return decision
    return await _write_automatic_snapshot(store, owner_id, session)


async def _detect_part_transition(
    session: GameSession, previous_turn: int, previous_scene: int,
    read_part_order: Callable[[str], Awaitable[tuple[str, ...]]] | None,
) -> SaveResultCode | None:
    if read_part_order is None or previous_scene == session.scene_id:
        return SaveResultCode.NOT_ATTEMPTED
    try:
        order = await read_part_order(session.chapter.chapter_id)
    except Exception:
        return SaveResultCode.AUTOMATIC_PART_DETECTION_FAILED
    if not session.ends_part(previous_turn, previous_scene, order):
        return SaveResultCode.NOT_ATTEMPTED
    return None


async def _write_automatic_snapshot(
    store: ProgressStore, owner_id: str | None, session: GameSession,
) -> SaveResultCode:
    try:
        snapshot = await store.read_snapshot(session, owner_id)
    except Exception:
        return SaveResultCode.AUTOMATIC_SNAPSHOT_FAILED
    if owner_id is None:
        return SaveResultCode.AUTOMATIC_SNAPSHOT_FAILED
    try:
        if await store.save_if_current(owner_id, snapshot) == "saved":
            return SaveResultCode.AUTOMATIC_SAVED
    except Exception:
        return SaveResultCode.AUTOMATIC_WRITE_FAILED
    return SaveResultCode.AUTOMATIC_WRITE_FAILED
