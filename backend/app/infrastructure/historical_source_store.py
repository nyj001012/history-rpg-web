from pymongo.asynchronous.database import AsyncDatabase

from ..domain.documents import COLLECTION_HISTORICAL_SOURCES, HistoricalSourceDocument


class HistoricalSourceStore:
    def __init__(self, database: AsyncDatabase):
        self.collection = database[COLLECTION_HISTORICAL_SOURCES]

    async def read_part_order(self, chapter_id: str) -> tuple[str, ...]:
        rows = await self.collection.find(
            {"chapter_id": chapter_id}, {"_id": 0, "source_id": 1},
        ).sort("sequence", 1).to_list()
        return tuple(row["source_id"] for row in rows)

    async def find_for_turn(
        self, chapter_id: str, turn: int, max_turn: int, limit: int = 3
    ) -> tuple[HistoricalSourceDocument, ...]:
        if limit <= 0:
            return ()
        query = {"chapter_id": chapter_id}
        count = await self.collection.count_documents(query)
        if not count:
            return ()

        # 첫 턴과 마지막 턴을 양 끝에 맞추고 경계에서는 조회 구간 전체를 옮긴다.
        center = round((turn - 1) * (count - 1) / max(1, max_turn - 1))
        offset = max(0, min(center - limit // 2, count - limit))
        cursor = self.collection.find(query).sort("sequence", 1).skip(offset).limit(limit)
        rows = await cursor.to_list(length=limit)
        return tuple(HistoricalSourceDocument.model_validate(row) for row in rows)
