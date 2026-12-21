from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import MongoSettings
from app.domain.documents import COLLECTION_PLAYTHROUGHS
from app.infrastructure.mongo_session_store import MongoSessionStore
from app.infrastructure.session_store import SessionStore


def test_lifespan_uses_in_memory_store_without_db_uri(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    create_client = Mock()
    monkeypatch.setattr(main, "create_mongo_client", create_client)
    app = main.create_app()

    with TestClient(app):
        assert isinstance(app.state.game_sessions, SessionStore)

    create_client.assert_not_called()


@pytest.fixture
def mongo_startup(monkeypatch):
    settings = MongoSettings(uri="mongodb://localhost:27017", db_name="game_test")
    monkeypatch.setenv("DB_URI", settings.uri)
    monkeypatch.setenv("DB_NAME", settings.db_name)
    database = MagicMock()
    database.__getitem__.side_effect = lambda name: getattr(database, name)
    mongo_client = Mock(get_database=Mock(return_value=database), close=AsyncMock())
    create_client = Mock(return_value=mongo_client)
    ensure_indexes = AsyncMock()
    monkeypatch.setattr(main, "create_mongo_client", create_client)
    monkeypatch.setattr(main, "ensure_indexes", ensure_indexes)
    return settings, database, mongo_client, create_client, ensure_indexes


def test_lifespan_uses_mongo_store_and_closes_client(mongo_startup):
    settings, database, mongo_client, create_client, ensure_indexes = mongo_startup
    insert = AsyncMock()
    database[COLLECTION_PLAYTHROUGHS].insert_one = insert
    database[COLLECTION_PLAYTHROUGHS].find_one = AsyncMock(return_value=None)
    database["users"].insert_one = AsyncMock()
    database["progress_save_coordinators"].find_one_and_update = AsyncMock(return_value={"run_order": 1})
    app = main.create_app()

    with TestClient(app) as client:
        create_client.assert_called_once_with(settings)
        mongo_client.get_database.assert_called_once_with(settings.db_name)
        ensure_indexes.assert_awaited_once_with(database)
        assert isinstance(app.state.game_sessions, MongoSessionStore)
        mongo_client.close.assert_not_called()

        response = client.post("/api/game/start", json={"chapter_id": "ch1_revolution"})

        assert response.status_code == 200
        insert.assert_awaited_once()
        assert insert.await_args.args[0]["playthrough_id"] == response.json()["session_id"]

    mongo_client.close.assert_awaited_once_with()


def test_lifespan_closes_mongo_client_when_index_initialization_fails(mongo_startup):
    _, database, mongo_client, _, ensure_indexes = mongo_startup
    ensure_indexes.side_effect = RuntimeError("index initialization failed")
    app = main.create_app()

    with pytest.raises(RuntimeError, match="index initialization failed"):
        with TestClient(app):
            pytest.fail("App startup succeeded after index initialization failed")

    ensure_indexes.assert_awaited_once_with(database)
    mongo_client.close.assert_awaited_once_with()
