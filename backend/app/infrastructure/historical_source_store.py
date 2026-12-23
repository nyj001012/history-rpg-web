import logging
from functools import cache

from pymongo.asynchronous.database import AsyncDatabase

from ..application.historical_sources import HistoricalSourceWindow
from ..domain.chapter.config import ChapterConfig
from ..domain.chapter.story_arc import (
    REVOLUTION_CHAPTER_ID,
    REVOLUTION_OPENING_SEQUENCES,
    source_position,
)
from .seed_historical_sources import DEFAULT_SEEDS_DIR, load_historical_source_seeds

from ..domain.documents import COLLECTION_HISTORICAL_SOURCES, HistoricalSourceDocument


_LOGGER = logging.getLogger(__name__)


class HistoricalSourceStore:
    def __init__(self, database: AsyncDatabase):
        self.collection = database[COLLECTION_HISTORICAL_SOURCES]

    async def read_part_order(self, chapter_id: str) -> tuple[str, ...]:
        rows = await self.collection.find(
            {"chapter_id": chapter_id}, {"_id": 0, "source_id": 1},
        ).sort("sequence", 1).to_list()
        return tuple(row["source_id"] for row in rows)

    async def find_opening_sources(self, chapter_id: str) -> tuple[HistoricalSourceDocument, ...]:
        query = {"chapter_id": chapter_id, "sequence": {"$in": REVOLUTION_OPENING_SEQUENCES}}
        rows = await self.collection.find(query).sort("sequence", 1).to_list()
        return tuple(HistoricalSourceDocument.model_validate(row) for row in rows)

    async def find_for_turn(
        self, chapter_id: str, turn: int, max_turn: int, limit: int = 3
    ) -> HistoricalSourceWindow:
        if limit <= 0:
            return HistoricalSourceWindow()
        query = {"chapter_id": chapter_id}
        count = await self.collection.count_documents(query)
        if not count:
            return HistoricalSourceWindow()

        center, offset = _window_positions(turn, max_turn, count, limit)
        cursor = self.collection.find(query).sort("sequence", 1).skip(offset).limit(limit)
        rows = await cursor.to_list(length=limit)
        sources = tuple(HistoricalSourceDocument.model_validate(row) for row in rows)
        index = center - offset
        return HistoricalSourceWindow(sources, sources[index] if index < len(sources) else None)


def _window_positions(turn: int, max_turn: int, count: int, limit: int) -> tuple[int, int]:
    center = source_position(turn, max_turn, count)
    offset = max(0, min(center - limit // 2, count - limit))
    return center, offset


@cache
def _bundled_revolution_sources() -> tuple[HistoricalSourceDocument, ...]:
    path = DEFAULT_SEEDS_DIR / f"{REVOLUTION_CHAPTER_ID}.json"
    try:
        sources = load_historical_source_seeds(path)
    except (OSError, ValueError) as error:
        _LOGGER.warning("번들 역사 사료 로드 실패 (%s)", type(error).__name__)
        return ()
    return tuple(sorted(sources, key=lambda source: source.sequence))


async def opening_sources(
    store: HistoricalSourceStore | None, chapter_id: str,
) -> tuple[HistoricalSourceDocument, ...]:
    if chapter_id != REVOLUTION_CHAPTER_ID:
        return ()
    if store is not None:
        try:
            sources = await store.find_opening_sources(chapter_id)
            if tuple(source.sequence for source in sources) == REVOLUTION_OPENING_SEQUENCES:
                return sources
        except Exception as error:
            _LOGGER.warning("오프닝 사료 조회 실패 (%s)", type(error).__name__)
    return tuple(
        source for source in _bundled_revolution_sources()
        if source.sequence in REVOLUTION_OPENING_SEQUENCES
    )


async def turn_sources(
    store: HistoricalSourceStore | None, chapter: ChapterConfig, turn: int,
) -> HistoricalSourceWindow:
    if store is not None:
        try:
            window = await store.find_for_turn(chapter.chapter_id, turn, chapter.max_turn)
            if window.focus is not None:
                return window
        except Exception as error:
            _LOGGER.warning("역사 사료 조회 실패 (%s)", type(error).__name__)
    if chapter.chapter_id != REVOLUTION_CHAPTER_ID:
        return HistoricalSourceWindow()
    sources = _bundled_revolution_sources()
    if not sources:
        return HistoricalSourceWindow()
    limit = 3
    center, offset = _window_positions(turn, chapter.max_turn, len(sources), limit)
    return HistoricalSourceWindow(sources[offset:offset + limit], sources[center])
