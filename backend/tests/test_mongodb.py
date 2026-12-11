import asyncio
import os
from uuid import uuid4

import pytest


EXPECTED_INDEXES = {
    "users": {
        (("user_id", 1),): {"unique": True},
        (("email", 1),): {
            "unique": True,
            "partialFilterExpression": {"email": {"$type": "string"}},
        },
        (("guest_hash", 1),): {
            "unique": True,
            "partialFilterExpression": {"guest_hash": {"$type": "string"}},
        },
    },
    "chapters": {(("chapter_id", 1),): {"unique": True}},
    "playthroughs": {
        (("playthrough_id", 1),): {"unique": True},
        (("user_id", 1), ("chapter_id", 1)): {"unique": False},
    },
    "play_logs": {
        (("playthrough_id", 1), ("turn_number", 1)): {"unique": True},
    },
    "clear_endings": {(("playthrough_id", 1),): {"unique": True}},
    "historical_sources": {
        (("source_id", 1),): {"unique": True},
        (("chapter_id", 1), ("sequence", 1)): {"unique": True},
        (("chapter_id", 1), ("event_sort_key", 1)): {"unique": False},
    },
}


async def _check_index_initialization(uri):
    from pymongo import AsyncMongoClient

    async with AsyncMongoClient(uri, serverSelectionTimeoutMS=3000) as client:
        await client.admin.command("ping")

        from app.infrastructure.mongodb_indexes import ensure_indexes

        database = client[f"history_rpg_test_{uuid4().hex}"]
        try:
            await ensure_indexes(database)
            first = {
                name: await database[name].index_information()
                for name in EXPECTED_INDEXES
            }
            await ensure_indexes(database)
            second = {
                name: await database[name].index_information()
                for name in EXPECTED_INDEXES
            }

            for name, expected in EXPECTED_INDEXES.items():
                actual = {tuple(index["key"]): index for index in first[name].values()}
                for key, options in expected.items():
                    assert key in actual, (name, key)
                    assert actual[key].get("unique", False) == options["unique"]
                    assert actual[key].get("partialFilterExpression") == options.get(
                        "partialFilterExpression"
                    )
            assert second == first
        finally:
            await client.drop_database(database.name)


def test_ensure_indexes_is_idempotent():
    """BE-45-02, BE-45-03, and BE-67-06 use a disposable MongoDB database."""
    uri = os.environ.get("DB_TEST_URI")
    if uri is None:
        pytest.skip("Set DB_TEST_URI to run the MongoDB integration test.")

    asyncio.run(_check_index_initialization(uri))
