import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest

from app import main
from app.application.historical_sources import HistoricalSourceWindow
from app.domain.documents import COLLECTION_HISTORICAL_SOURCES
from app.infrastructure.seed_historical_sources import DEFAULT_SEEDS_DIR, load_historical_source_seeds
from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision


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

    def find(self, query, projection=None):
        rows = [row for row in self.rows if row["chapter_id"] == query["chapter_id"]]
        if "sequence" in query:
            rows = [row for row in rows if row["sequence"] in query["sequence"]["$in"]]
        return Cursor(rows)

    async def count_documents(self, query):
        return len(self.find(query).rows)


def test_turn_window(sources):
    from app.infrastructure.historical_source_store import HistoricalSourceStore

    rows = [s.model_dump() for s in reversed(sources)]
    rows.extend(dict(r, chapter_id="two") for r in rows[:2])
    rows.append(dict(rows[0], chapter_id="one"))
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})
    for chapter, current, expected, focus in [
        (CHAPTER, 1, (1, 2, 3), 1),
        (CHAPTER, 6, (5, 6, 7), 6),
        (CHAPTER, 12, (10, 11, 12), 12),
        ("two", 6, (11, 12), 11),
        ("one", 6, (12,), 12),
        ("empty", 6, (), None),
    ]:
        result = asyncio.run(store.find_for_turn(chapter, current, 12))
        assert tuple(source.sequence for source in result.sources) == expected
        assert (result.focus.sequence if result.focus else None) == focus


def test_opening_reads_only_first_two_rows_and_accepts_pre_migration_documents(sources):
    from app.infrastructure.historical_source_store import HistoricalSourceStore

    rows = [source.model_dump(exclude={"stage"}) for source in reversed(sources)]
    rows += [dict(row, chapter_id="other") for row in rows]
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})
    opening = asyncio.run(store.find_opening_sources(CHAPTER))
    assert tuple(source.sequence for source in opening) == (1, 2)
    assert all(source.stage is None for source in opening)


def test_invalid_opening_stage_uses_bundled_sources(sources):
    from app.infrastructure.historical_source_store import HistoricalSourceStore, opening_sources

    rows = [source.model_dump() for source in sources]
    rows[0]["stage"] = "resolution"
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})

    assert asyncio.run(opening_sources(store, CHAPTER)) == tuple(sources[:2])


@pytest.mark.parametrize("mode", ["connected", "offline", "error"])
def test_b10_turn_sources(mode, sources, monkeypatch, caplog):
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setattr(logging.getLogger("app.infrastructure.historical_source_store"), "handlers", [caplog.handler])
    gm = FakeGMTransport(decision())
    app = main.create_app(gm_transport=gm)
    capture = AsyncMock(wraps=main.get_gm_decision)
    monkeypatch.setattr(main, "get_gm_decision", capture)
    expected = tuple(sources[:3])
    focus = expected[0]
    store = AsyncMock()
    store.find_for_turn.return_value = HistoricalSourceWindow(expected, focus)
    if mode == "error":
        store.find_for_turn.side_effect = RuntimeError("offline")

    async def run():
        async with app.router.lifespan_context(app):
            assert app.state.historical_sources is None
            if mode != "offline":
                app.state.historical_sources = store
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                opening_response = await client.post(START, json={"chapter_id": CHAPTER})
                assert opening_response.status_code == 200
                opening = opening_response.json()
                turn_response = await client.post(TURN, json={
                    "session_id": opening["session_id"], "player_input": "이웃과 이야기한다",
                })
                assert turn_response.status_code == 200
                assert turn_response.json()["turn"] == opening["turn"] + 1
                return opening

    opening = asyncio.run(run())
    if mode != "offline":
        assert [call.args for call in store.find_for_turn.await_args_list] == [
            (CHAPTER, 1, opening["max_turn"]),
            (CHAPTER, opening["turn"] + 1, opening["max_turn"]),
        ]
    if mode == "error":
        assert any(r.name == "app.infrastructure.historical_source_store" and r.levelno == logging.WARNING for r in caplog.records)
    assert capture.await_args.args[0].historical_sources == expected
    for field in ("persona", "stats", "current_trust", "scene_id"):
        assert gm.calls[0][1][field] == opening[field]
    assert gm.calls[0][1]["focus_source_sequence"] == focus.sequence
    assert gm.calls[0][1]["narrative_stage"] == focus.stage
    assert gm.calls[0][1]["historical_sources"] == [
        {
            "sequence": s.sequence,
            "stage": s.stage,
            "event_sort_key": s.event_sort_key,
            "event_date_label": s.event_date_label,
            "title": s.title,
            "summary": s.summary,
            "key_figures": list(s.key_figures),
            "citations": [c.source_name for c in s.citations],
        }
        for s in expected
    ]


@pytest.mark.parametrize("corrupt", [None, "missing", "wrong-sequence", "wrong-stage"])
def test_revolution_store_and_bundled_sources_share_pacing(sources, corrupt):
    from app.domain.chapter.constants import CHAPTERS
    from app.infrastructure.historical_source_store import HistoricalSourceStore, turn_sources

    rows = [source.model_dump() for source in reversed(sources)]
    if corrupt == "missing":
        rows.pop()
    if corrupt == "wrong-sequence":
        rows[0]["sequence"] = 99
    if corrupt == "wrong-stage":
        rows[0]["stage"] = "setup"
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})

    async def compare():
        for turn_number, expected_center in ((2, 1), (3, 2), (5, 3), (21, 8), (42, 12)):
            stored = await turn_sources(store, CHAPTERS[CHAPTER], turn_number)
            bundled = await turn_sources(None, CHAPTERS[CHAPTER], turn_number)
            assert stored == bundled
            assert stored.focus.sequence == expected_center

    asyncio.run(compare())


@pytest.mark.parametrize("connected", [False, True], ids=["bundled", "stored"])
def test_revolution_auto_save_requires_both_source_and_scene_to_advance(sources, monkeypatch, connected):
    from app.infrastructure.historical_source_store import HistoricalSourceStore

    monkeypatch.setenv("DB_URI", "")
    scenes = [2, 2, 2, 3, 3]
    gm = FakeGMTransport(*(decision(scene_id=scene) for scene in scenes))
    app = main.create_app(gm_transport=gm)
    rows = [source.model_dump() for source in sources]
    store = HistoricalSourceStore({COLLECTION_HISTORICAL_SOURCES: Collection(rows)})

    async def play():
        async with app.router.lifespan_context(app):
            if connected:
                app.state.historical_sources = store
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                start = (await client.post(START, json={"chapter_id": CHAPTER})).json()
                return [
                    (await client.post(TURN, json={
                        "session_id": start["session_id"], "player_input": "다음 소식을 알아본다",
                    })).json()
                    for _ in scenes
                ]

    results = asyncio.run(play())
    assert [(result["turn"], result["save"]["status"]) for result in results] == [
        (2, "not_attempted"), (3, "not_attempted"), (4, "not_attempted"),
        (5, "saved"), (6, "not_attempted"),
    ]
