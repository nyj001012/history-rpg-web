import asyncio
import logging
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import main
from app.domain.documents import COLLECTION_HISTORICAL_SOURCES
from app.infrastructure.seed_historical_sources import DEFAULT_SEEDS_DIR, load_historical_source_seeds
from test_game_api import CHAPTER, FakeGMTransport, decision, start, turn


@pytest.fixture
def sources():
    return load_historical_source_seeds(DEFAULT_SEEDS_DIR / f"{CHAPTER}.json")


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def sort(self, key, direction):
        self.rows.sort(key=lambda row: row[key], reverse=direction < 0)
        return self

    def skip(self, count):
        self.rows = self.rows[count:]
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    async def to_list(self, length=None):
        return self.rows[:length]


class Collection:
    def __init__(self, rows):
        self.rows = rows

    def find(self, query):
        return Cursor([r for r in self.rows if r["chapter_id"] == query["chapter_id"]])

    async def count_documents(self, query):
        return len(self.find(query).rows)


def test_turn_window(sources):
    from app.infrastructure.historical_source_store import HistoricalSourceStore

    rows = [s.model_dump() for s in reversed(sources)]
    rows.extend(dict(r, chapter_id="two") for r in rows[:2])
    rows.append(dict(rows[0], chapter_id="one"))
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})
    for chapter, current, expected in [
        (CHAPTER, 1, (1, 2, 3)),
        (CHAPTER, 6, (5, 6, 7)),
        (CHAPTER, 12, (10, 11, 12)),
        ("two", 6, (11, 12)),
        ("one", 6, (12,)),
        ("empty", 6, ()),
    ]:
        result = asyncio.run(store.find_for_turn(chapter, current, 12))
        assert isinstance(result, tuple)
        assert tuple(s.sequence for s in result) == expected


@pytest.mark.parametrize("mode", ["connected", "offline", "error"])
def test_b10_turn_sources(mode, sources, monkeypatch, caplog):
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setattr(logging.getLogger(main.__name__), "handlers", [caplog.handler])
    gm = FakeGMTransport(decision())
    app = main.create_app(gm_transport=gm)
    capture = AsyncMock(wraps=main.get_gm_decision)
    monkeypatch.setattr(main, "get_gm_decision", capture)
    expected = tuple(sources[4:7]) if mode == "connected" else ()
    with TestClient(app) as client:
        assert app.state.historical_sources is None
        if mode != "offline":
            store = AsyncMock()
            store.find_for_turn.return_value = expected
            if mode == "error":
                store.find_for_turn.side_effect = RuntimeError("offline")
            app.state.historical_sources = store
        opening = start(client)
        assert turn(client, opening["session_id"])["turn"] == opening["turn"] + 1
    if mode != "offline":
        store.find_for_turn.assert_awaited_once_with(
            CHAPTER, opening["turn"], main.CHAPTERS[CHAPTER].max_turn
        )
    if mode == "error":
        assert any(r.name == main.__name__ and r.levelno == logging.WARNING for r in caplog.records)
    assert capture.await_args.args[0].historical_sources == expected
    for field in ("persona", "stats", "current_trust", "scene_id"):
        assert gm.calls[0][1][field] == opening[field]
    assert gm.calls[0][1]["historical_sources"] == [
        {
            "sequence": s.sequence,
            "event_date_label": s.event_date_label,
            "title": s.title,
            "summary": s.summary,
            "key_figures": list(s.key_figures),
            "citations": [c.source_name for c in s.citations],
        }
        for s in expected
    ]
