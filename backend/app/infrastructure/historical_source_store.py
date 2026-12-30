import logging
from functools import cache

from pydantic import ValidationError
from pymongo.asynchronous.database import AsyncDatabase

from ..application.historical_sources import HistoricalSourceWindow, source_stage
from ..domain.chapter.config import ChapterConfig
from ..domain.chapter.story_arc import (
    REVOLUTION_CHAPTER_ID,
    REVOLUTION_MAX_TURN,
    REVOLUTION_OPENING_SEQUENCES,
    REVOLUTION_SOURCE_END_TURNS,
    source_position,
    stage_for_source,
)
from .seed_historical_sources import DEFAULT_SEEDS_DIR, load_historical_source_seeds

from ..domain.documents import COLLECTION_HISTORICAL_SOURCES, HistoricalSourceDocument


_LOGGER = logging.getLogger(__name__)
_REVOLUTION_SEQUENCES = tuple(range(1, len(REVOLUTION_SOURCE_END_TURNS) + 1))


class HistoricalSourceStore:
    def __init__(self, database: AsyncDatabase):
        self.collection = database[COLLECTION_HISTORICAL_SOURCES]

    async def read_part_order(
        self, chapter_id: str, *, strict_revolution: bool = False,
    ) -> tuple[str, ...]:
        if strict_revolution:
            sources = await self._read_revolution_sources()
            return tuple(source.source_id for source in sources or _bundled_revolution_sources())
        rows = await self.collection.find(
            {"chapter_id": chapter_id}, {"_id": 0, "source_id": 1},
        ).sort("sequence", 1).to_list()
        return tuple(row["source_id"] for row in rows)

    async def _read_revolution_sources(self) -> tuple[HistoricalSourceDocument, ...]:
        cursor = self.collection.find({"chapter_id": REVOLUTION_CHAPTER_ID}).sort("sequence", 1)
        rows = await cursor.limit(len(_REVOLUTION_SEQUENCES) + 1).to_list()
        if tuple(row.get("sequence") for row in rows) != _REVOLUTION_SEQUENCES:
            return ()
        try:
            sources = tuple(HistoricalSourceDocument.model_validate(row) for row in rows)
        except ValidationError:
            return ()
        return sources if _match_revolution_stages(sources) else ()

    async def find_opening_sources(self, chapter_id: str) -> tuple[HistoricalSourceDocument, ...]:
        query = {"chapter_id": chapter_id, "sequence": {"$in": REVOLUTION_OPENING_SEQUENCES}}
        rows = await self.collection.find(query).sort("sequence", 1).to_list()
        return tuple(HistoricalSourceDocument.model_validate(row) for row in rows)

    async def find_for_turn(
        self, chapter_id: str, turn: int, max_turn: int, limit: int = 3
    ) -> HistoricalSourceWindow:
        if limit <= 0:
            return HistoricalSourceWindow()
        if chapter_id == REVOLUTION_CHAPTER_ID and max_turn == REVOLUTION_MAX_TURN:
            sources = await self._read_revolution_sources()
            return _source_window(sources, chapter_id, turn, max_turn, limit)
        query = {"chapter_id": chapter_id}
        count = await self.collection.count_documents(query)
        if not count:
            return HistoricalSourceWindow()

        center, offset = _window_positions(turn, max_turn, count, limit, chapter_id)
        cursor = self.collection.find(query).sort("sequence", 1).skip(offset).limit(limit)
        rows = await cursor.to_list(length=limit)
        sources = tuple(HistoricalSourceDocument.model_validate(row) for row in rows)
        index = center - offset
        return HistoricalSourceWindow(sources, sources[index] if index < len(sources) else None, count)


def _window_positions(
    turn: int, max_turn: int, count: int, limit: int, chapter_id: str | None = None,
) -> tuple[int, int]:
    center = source_position(turn, max_turn, count, chapter_id)
    offset = max(0, min(center - limit // 2, count - limit))
    return center, offset


def _match_revolution_stages(sources: tuple[HistoricalSourceDocument, ...]) -> bool:
    return all(
        source_stage(source) == stage_for_source(REVOLUTION_CHAPTER_ID, source.sequence)
        for source in sources
    )


def _source_window(
    sources: tuple[HistoricalSourceDocument, ...], chapter_id: str, turn: int,
    max_turn: int, limit: int,
) -> HistoricalSourceWindow:
    if not sources:
        return HistoricalSourceWindow()
    center, offset = _window_positions(turn, max_turn, len(sources), limit, chapter_id)
    return HistoricalSourceWindow(sources[offset:offset + limit], sources[center], len(sources))


@cache
def _bundled_revolution_sources() -> tuple[HistoricalSourceDocument, ...]:
    path = DEFAULT_SEEDS_DIR / f"{REVOLUTION_CHAPTER_ID}.json"
    try:
        sources = load_historical_source_seeds(path)
    except (OSError, ValueError) as error:
        _LOGGER.warning("번들 역사 사료 로드 실패 (%s)", type(error).__name__)
        return ()
    return tuple(sorted(sources, key=lambda source: source.sequence))


async def read_turn_part_order(
    store: HistoricalSourceStore | None, chapter_id: str, *, revolution_pacing: bool,
) -> tuple[str, ...]:
    if store is not None:
        if revolution_pacing:
            return await store.read_part_order(chapter_id, strict_revolution=True)
        return await store.read_part_order(chapter_id)
    if revolution_pacing:
        return tuple(source.source_id for source in _bundled_revolution_sources())
    return ()


async def opening_sources(
    store: HistoricalSourceStore | None, chapter_id: str,
) -> tuple[HistoricalSourceDocument, ...]:
    if chapter_id != REVOLUTION_CHAPTER_ID:
        return ()
    if store is not None:
        try:
            sources = await store.find_opening_sources(chapter_id)
            if (tuple(source.sequence for source in sources) == REVOLUTION_OPENING_SEQUENCES
                    and _match_revolution_stages(sources)):
                return sources
        except Exception as error:
            _LOGGER.warning("오프닝 사료 조회 실패 (%s)", type(error).__name__)
    return tuple(
        source for source in _bundled_revolution_sources()
        if source.sequence in REVOLUTION_OPENING_SEQUENCES
    )


async def turn_sources(
    store: HistoricalSourceStore | None, chapter: ChapterConfig, turn: int,
    *, max_turn: int | None = None,
) -> HistoricalSourceWindow:
    max_turn = chapter.max_turn if max_turn is None else max_turn
    if store is not None:
        try:
            window = await store.find_for_turn(chapter.chapter_id, turn, max_turn)
            if window.focus is not None:
                return window
        except Exception as error:
            _LOGGER.warning("역사 사료 조회 실패 (%s)", type(error).__name__)
    if chapter.chapter_id != REVOLUTION_CHAPTER_ID:
        return HistoricalSourceWindow()
    return _source_window(_bundled_revolution_sources(), chapter.chapter_id, turn, max_turn, 3)
