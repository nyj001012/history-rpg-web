from pymongo import ASCENDING, IndexModel
from pymongo.asynchronous.database import AsyncDatabase

from ..domain.documents import (
    COLLECTION_CHAPTERS,
    COLLECTION_CLEAR_ENDINGS,
    COLLECTION_HISTORICAL_SOURCES,
    COLLECTION_PLAY_LOGS,
    COLLECTION_PLAYTHROUGHS,
    COLLECTION_USERS,
)


_COLLECTION_INDEXES = {
    COLLECTION_USERS: [
        IndexModel([("user_id", ASCENDING)], unique=True),
        IndexModel(
            [("email", ASCENDING)],
            unique=True,
            partialFilterExpression={"email": {"$type": "string"}},
        ),
        IndexModel(
            [("guest_hash", ASCENDING)],
            unique=True,
            partialFilterExpression={"guest_hash": {"$type": "string"}},
        ),
    ],
    COLLECTION_CHAPTERS: [
        IndexModel([("chapter_id", ASCENDING)], unique=True),
    ],
    COLLECTION_PLAYTHROUGHS: [
        IndexModel([("playthrough_id", ASCENDING)], unique=True),
        IndexModel([("user_id", ASCENDING), ("chapter_id", ASCENDING)]),
    ],
    COLLECTION_PLAY_LOGS: [
        IndexModel([("playthrough_id", ASCENDING), ("turn_number", ASCENDING)], unique=True),
    ],
    COLLECTION_CLEAR_ENDINGS: [
        IndexModel([("playthrough_id", ASCENDING)], unique=True),
    ],
    COLLECTION_HISTORICAL_SOURCES: [
        IndexModel([("source_id", ASCENDING)], unique=True),
        IndexModel([("chapter_id", ASCENDING), ("sequence", ASCENDING)], unique=True),
        IndexModel([("chapter_id", ASCENDING), ("event_sort_key", ASCENDING)]),
    ],
}


async def ensure_indexes(database: AsyncDatabase) -> None:
    """Create the required indexes, reusing matching indexes on repeated calls."""
    for collection_name, indexes in _COLLECTION_INDEXES.items():
        await database[collection_name].create_indexes(indexes)
