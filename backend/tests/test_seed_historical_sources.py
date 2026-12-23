import asyncio
import json
import os
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient

from app.domain.chapter.story_arc import stage_for_source
from app.domain.documents import COLLECTION_HISTORICAL_SOURCES
from app.infrastructure.seed_historical_sources import (
    DEFAULT_SEEDS_DIR,
    load_historical_source_seeds,
    seed_historical_sources,
)


def test_load_revolution_seeds():
    sources = load_historical_source_seeds(DEFAULT_SEEDS_DIR / "ch1_revolution.json")

    assert len(sources) == 12
    assert [source.sequence for source in sources] == list(range(1, 13))
    assert [source.source_id for source in sources] == [
        f"ch1_revolution_src_{sequence:03d}" for sequence in range(1, 13)
    ]
    assert {source.chapter_id for source in sources} == {"ch1_revolution"}
    assert [source.stage for source in sources] == [
        "setup", "setup", "development", "development", "development", "development",
        "crisis", "crisis", "crisis", "climax", "resolution", "resolution",
    ]
    assert all(source.stage == stage_for_source(source.chapter_id, source.sequence) for source in sources)
    sort_keys = [source.event_sort_key for source in sources]
    assert sort_keys == sorted(sort_keys)
    assert all(source.citations for source in sources)
    assert all(
        citation.source_name.strip() for source in sources for citation in source.citations
    )


@pytest.mark.parametrize(
    ("changes", "duplicate_key"),
    [
        ({"sequence": 2}, "source_id"),
        ({"source_id": "another_source"}, "sequence"),
    ],
)
def test_load_rejects_duplicates_across_files(tmp_path, changes, duplicate_key):
    source = load_historical_source_seeds(DEFAULT_SEEDS_DIR / "ch1_revolution.json")[0]
    document = source.model_dump(mode="json")
    for filename, payload in (
        ("01.json", document),
        ("02.json", document | changes),
    ):
        (tmp_path / filename).write_text(json.dumps([payload]), encoding="utf-8")

    with pytest.raises(ValueError, match=duplicate_key):
        load_historical_source_seeds(tmp_path)


def test_seed_historical_sources_is_idempotent():
    uri = os.environ.get("DB_TEST_URI")
    if not uri:
        pytest.skip("Set DB_TEST_URI to run the MongoDB integration test.")

    async def check():
        sources = load_historical_source_seeds()
        async with AsyncMongoClient(uri, serverSelectionTimeoutMS=5000) as client:
            database = client.get_database(f"history_rpg_test_seeds_{uuid4().hex}")
            try:
                first = await seed_historical_sources(database, sources)
                second = await seed_historical_sources(database, sources)

                assert first.total == second.total == 12
                assert first.inserted == 12
                assert second.inserted == 0

                collection = database[COLLECTION_HISTORICAL_SOURCES]
                assert await collection.count_documents({}) == 12
                cursor = collection.find(
                    {"chapter_id": "ch1_revolution"}, {"_id": 0}
                ).sort("sequence", 1)
                assert [document async for document in cursor] == [
                    source.model_dump(mode="json") for source in sources
                ]
            finally:
                await client.drop_database(database.name)

    asyncio.run(check())
