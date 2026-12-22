from asyncio import Lock
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from secrets import token_urlsafe

from ..domain.chapter.config import ChapterConfig
from ..domain.documents.progress_saves import ProgressSaveDocument, ProgressSnapshotDocument
from ..domain.session.exceptions import SessionNotFound
from ..domain.session.game_session import GameSession
from ..domain.session.snapshot import SessionSnapshot
from ..schemas.persona import Opening


@dataclass
class _SessionEntry:
    session: GameSession
    user_id: str | None
    run_order: int
    lock: Lock = field(default_factory=Lock)


class SessionStore:
    def __init__(self) -> None:
        self._entries: dict[str, _SessionEntry] = {}
        self._guests: set[str] = set()
        self._progress: dict[tuple[str, str], ProgressSaveDocument] = {}
        self._latest: dict[tuple[str, str], int] = {}
        self._endings: dict[str, ProgressSnapshotDocument] = {}
        self._run_order = 0

    def find_guest(self, token: str | None) -> str | None:
        return token if token in self._guests else None

    def create_guest(self) -> tuple[str, str]:
        token = token_urlsafe(32)
        self._guests.add(token)
        return token, token

    def create(
        self, chapter: ChapterConfig, opening: Opening | None = None,
        user_id: str | None = None,
    ) -> GameSession:
        session_id = token_urlsafe(32)
        while session_id in self._entries:
            session_id = token_urlsafe(32)
        session = GameSession(session_id, chapter, opening)
        self._run_order += 1
        self._entries[session_id] = _SessionEntry(session, user_id, self._run_order)
        return session

    @asynccontextmanager
    async def locked(
        self, session_id: str, *, owner_id: str | None = None, enforce_owner: bool = False,
        owned_only: bool = False,
    ) -> AsyncIterator[GameSession]:
        entry = self._entries.get(session_id)
        if entry is None or (enforce_owner and entry.user_id != owner_id) or (owned_only and not owner_id):
            raise SessionNotFound
        async with entry.lock:
            yield entry.session

    async def read_snapshot(self, session: GameSession, owner_id: str | None) -> SessionSnapshot:
        if owner_id is None or self._entries[session.session_id].user_id != owner_id:
            raise SessionNotFound
        return session.snapshot(session.turn, session.confirmed_history)

    async def save_if_current(self, owner_id: str, snapshot: SessionSnapshot) -> str:
        entry = self._entries[snapshot.session_id]
        key = (owner_id, snapshot.chapter_id)
        if entry.session.ending is not None:
            return "session_ended"
        if entry.session.turn != snapshot.turn:
            return "turn_mismatch"
        if self._latest.get(key, 0) > entry.run_order:
            return "save_superseded"
        previous = self._progress.get(key)
        if previous is None or (previous.run_order, previous.turn) < (entry.run_order, snapshot.turn):
            document = ProgressSnapshotDocument.model_validate(snapshot.model_dump())
            self._progress[key] = ProgressSaveDocument(
                user_id=owner_id, chapter_id=snapshot.chapter_id, playthrough_id=snapshot.session_id,
                run_order=entry.run_order, turn=snapshot.turn,
                saved_at=datetime.now(UTC).replace(microsecond=0), snapshot=document,
            )
            self._latest[key] = entry.run_order
        return "saved"

    async def archive_once(self, owner_id: str, snapshot: SessionSnapshot) -> None:
        document = ProgressSnapshotDocument.model_validate(snapshot.model_dump())
        self._endings.setdefault(snapshot.session_id, document)

    async def delete_for_archived_run(self, owner_id: str, snapshot: SessionSnapshot) -> None:
        key = (owner_id, snapshot.chapter_id)
        previous = self._progress.get(key)
        if previous is not None and previous.playthrough_id == snapshot.session_id:
            del self._progress[key]
