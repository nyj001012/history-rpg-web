import asyncio

import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.config import MongoSettings
from app.infrastructure.mongodb import create_mongo_client, get_database


def test_mongo_settings_use_defaults_without_environment(monkeypatch):
    """BE-44-01"""
    monkeypatch.delenv("DB_URI", raising=False)
    monkeypatch.delenv("DB_NAME", raising=False)

    settings = MongoSettings.from_environment()

    assert settings.uri == ""
    assert settings.db_name == "history_rpg"
    assert settings.timeout_ms == 5000


def test_mongo_settings_read_environment_and_hide_uri(monkeypatch):
    """BE-44-01"""
    uri = "mongodb://test_mongo_user:test_mongo_password@localhost:27017"
    monkeypatch.setenv("DB_URI", uri)
    monkeypatch.setenv("DB_NAME", "world_history")

    settings = MongoSettings.from_environment()

    assert settings.uri == uri
    assert settings.db_name == "world_history"
    settings_repr = repr(settings)
    assert uri not in settings_repr
    assert "test_mongo_user" not in settings_repr
    assert "test_mongo_password" not in settings_repr


def test_create_mongo_client_rejects_empty_uri():
    """BE-44-02"""
    settings = MongoSettings(uri="", db_name="history_rpg")

    with pytest.raises(ValueError):
        create_mongo_client(settings)


def test_mongo_client_and_database_use_configured_options():
    """BE-44-02"""
    settings = MongoSettings(
        uri="mongodb://localhost:27017/uri_database",
        db_name="configured_database",
        timeout_ms=1234,
    )

    async def verify_client_and_database():
        client = create_mongo_client(settings)
        assert isinstance(client, AsyncMongoClient)
        try:
            assert client.options.server_selection_timeout == pytest.approx(1.234)
            database = get_database(client, settings)
            assert isinstance(database, AsyncDatabase)
            assert database.name == "configured_database"
            assert database.client is client
        finally:
            await client.close()

    asyncio.run(verify_client_and_database())
