from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from ..config import MongoSettings


MAX_BSON_DOCUMENT_BYTES = 16_777_216  # 16 MiB


def create_mongo_client(settings: MongoSettings) -> AsyncMongoClient:
    if not settings.uri.strip():
        raise ValueError("DB_URI must be set to create a MongoDB client")

    return AsyncMongoClient(
        settings.uri,
        connect=False,
        serverSelectionTimeoutMS=settings.timeout_ms,
    )


def get_database(client: AsyncMongoClient, settings: MongoSettings) -> AsyncDatabase:
    return client.get_database(settings.db_name)
