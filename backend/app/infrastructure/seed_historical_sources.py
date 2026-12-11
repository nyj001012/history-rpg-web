import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pymongo.asynchronous.database import AsyncDatabase

from ..config import MongoSettings
from ..domain.documents import COLLECTION_HISTORICAL_SOURCES, HistoricalSourceDocument
from .mongodb import create_mongo_client, get_database
from .mongodb_indexes import ensure_indexes


DEFAULT_SEEDS_DIR = Path(__file__).resolve().parents[3] / "data" / "historical_sources"


@dataclass(frozen=True)
class SeedResult:
    total: int
    inserted: int
    updated: int


def load_historical_source_seeds(
    path: Path = DEFAULT_SEEDS_DIR,
) -> list[HistoricalSourceDocument]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    sources = []
    source_ids: set[str] = set()
    chapter_sequences: set[tuple[str, int]] = set()

    for file in files:
        with file.open(encoding="utf-8") as seed_file:
            records = json.load(seed_file)
        if not isinstance(records, list):
            raise ValueError(f"{file}: Expected a JSON array of historical sources")

        for record in records:
            doc = HistoricalSourceDocument.model_validate(record)
            chapter_sequence = (doc.chapter_id, doc.sequence)
            if doc.source_id in source_ids:
                raise ValueError(f"{file}: Duplicate source_id {doc.source_id!r}")
            if chapter_sequence in chapter_sequences:
                raise ValueError(f"{file}: Duplicate (chapter_id, sequence) {chapter_sequence!r}")

            sources.append(doc)
            source_ids.add(doc.source_id)
            chapter_sequences.add(chapter_sequence)

    return sources


async def seed_historical_sources(
    database: AsyncDatabase, sources: Sequence[HistoricalSourceDocument]
) -> SeedResult:
    await ensure_indexes(database)
    collection = database[COLLECTION_HISTORICAL_SOURCES]
    inserted = 0
    updated = 0

    for doc in sources:
        result = await collection.replace_one(
            {"source_id": doc.source_id}, doc.model_dump(), upsert=True
        )
        if result.upserted_id is not None:
            inserted += 1
        else:
            updated += 1

    return SeedResult(total=len(sources), inserted=inserted, updated=updated)


async def _main() -> None:
    sources = load_historical_source_seeds()
    settings = MongoSettings.from_environment()
    client = create_mongo_client(settings)
    try:
        result = await seed_historical_sources(get_database(client, settings), sources)
        print(f"total={result.total} inserted={result.inserted} updated={result.updated}")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(_main())
