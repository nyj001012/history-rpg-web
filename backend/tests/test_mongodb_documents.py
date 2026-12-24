import asyncio

import pytest
from pydantic import ValidationError
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.config import MongoSettings
from app.infrastructure.mongodb import create_mongo_client, get_database


def test_mongo_settings_use_defaults_without_environment(monkeypatch, tmp_path):
    """BE-44-01"""
    monkeypatch.setattr("app.config.DEFAULT_ENV_PATH", tmp_path / ".env")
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


@pytest.fixture
def historical_source_data():
    return {
        "source_id": "letter-1789-07-14",
        "chapter_id": "ch1_revolution",
        "sequence": 1,
        "event_date_label": "1789년 7월 14일",
        "event_sort_key": "1789-07-14",
        "title": "당일 기록",
        "summary": "사건이 발생한 날에 남은 기록을 정리했다.",
        "excerpt": "목격자의 기록을 발췌했다.",
        "source_type": "primary",
        "key_figures": ["기록자"],
        "tags": ["편지", "프랑스 혁명"],
        "citations": [
            {
                "source_name": "목격자의 편지",
                "author": "기록자",
                "published_year": "1789",
                "url": "https://example.com/letter",
                "note": "2쪽",
            },
            {
                "source_name": "보존 문서 목록",
                "author": None,
                "published_year": None,
                "url": None,
                "note": None,
            },
        ],
        "metadata": {
            "archive": {"shelf": "A12", "pages": [2, 3]},
            "transcriptions": [{"language": "fr", "verified": True}, None],
        },
    }


def test_historical_source_round_trips_with_citations(historical_source_data):
    """BE-67-01"""
    from app.domain.documents import HistoricalSourceDocument, SourceCitation

    document = HistoricalSourceDocument.model_validate(historical_source_data)
    restored = HistoricalSourceDocument.model_validate_json(document.model_dump_json())

    assert all(isinstance(citation, SourceCitation) for citation in restored.citations)
    assert restored.stage is None
    assert restored.model_dump(exclude={"stage"}) == historical_source_data

    staged = HistoricalSourceDocument.model_validate({**historical_source_data, "stage": "development"})
    assert HistoricalSourceDocument.model_validate_json(staged.model_dump_json()).stage == "development"
    with pytest.raises(ValidationError):
        HistoricalSourceDocument.model_validate({**historical_source_data, "stage": "unknown"})


def test_historical_source_requires_citations(historical_source_data):
    """BE-67-01"""
    from app.domain.documents import HistoricalSourceDocument

    del historical_source_data["citations"]
    with pytest.raises(ValidationError):
        HistoricalSourceDocument.model_validate(historical_source_data)


@pytest.mark.parametrize(
    "invalid_fields",
    [
        pytest.param({"citations": []}, id="empty-citations"),
        pytest.param({"citations": [{"source_name": ""}]}, id="empty-source-name"),
        pytest.param({"citations": [{"source_name": " \t"}]}, id="blank-source-name"),
        pytest.param({"sequence": 0}, id="zero-sequence"),
        pytest.param({"sequence": -1}, id="negative-sequence"),
    ],
)
def test_historical_source_rejects_invalid_fields(historical_source_data, invalid_fields):
    """BE-67-01"""
    from app.domain.documents import HistoricalSourceDocument

    with pytest.raises(ValidationError):
        HistoricalSourceDocument.model_validate(historical_source_data | invalid_fields)


def test_historical_source_documents_are_publicly_exported():
    """BE-67-08"""
    from app.domain import documents
    from app.domain.documents import (
        COLLECTION_HISTORICAL_SOURCES,
        HistoricalSourceDocument,
        SourceCitation,
    )

    assert COLLECTION_HISTORICAL_SOURCES == "historical_sources"
    assert {
        "COLLECTION_HISTORICAL_SOURCES",
        HistoricalSourceDocument.__name__,
        SourceCitation.__name__,
    } <= set(documents.__all__)
