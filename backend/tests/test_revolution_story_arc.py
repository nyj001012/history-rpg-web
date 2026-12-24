import asyncio

import httpx
import pytest

from app.main import create_app
from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision


@pytest.mark.parametrize("persona", ["삼부회 의원과 교류하는 귀족", "빵값을 걱정하는 파리 인쇄공"])
def test_opening_supplies_two_sources_without_revealing_future_events(persona, monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    opening = FakeGMTransport({
        "persona": [{"key": "직업", "value": persona}],
        "stats": {"trust": 50, "wealth": 35, "influence": 35},
        "narrative": "삼부회가 열리기 전날입니다.",
        "scene_id": 1,
        "choices": ["소식을 알아본다"],
    })
    app = create_app(opening_transport=opening)

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                return await client.post(START, json={"chapter_id": CHAPTER, "persona_input": persona})

    response = asyncio.run(run())
    assert response.status_code == 200
    assert response.json()["persona"] == [{"key": "직업", "value": persona}]
    instruction, context = opening.calls[0]
    assert context["persona_input"] == persona
    assert context["scene_date"] == "1789-05-04"
    assert context["narrative_stage"] == "setup"
    assert [source["sequence"] for source in context["historical_sources"]] == [1, 2]
    assert all(source["stage"] == "setup" for source in context["historical_sources"])
    assert all(source["event_sort_key"] > context["scene_date"] for source in context["historical_sources"])
    assert "표결" in instruction and "빵값" in instruction and "미래" in instruction


def test_default_opening_is_also_the_eve(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    app = create_app(opening_transport=FakeGMTransport(TimeoutError()))

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                return await client.post(START, json={"chapter_id": CHAPTER})

    response = asyncio.run(run())
    assert response.status_code == 200
    opening = response.json()
    assert "1789년 5월 4일" in opening["narrative"]
    assert "삼부회" in opening["narrative"]
    assert "바스티유" not in opening["narrative"]
    assert opening["choices"]


def test_turn_context_marks_center_and_stage_throughout_chapter(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    gm = FakeGMTransport(*(decision() for _ in range(41)))
    app = create_app(gm_transport=gm)

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                response = await client.post(START, json={"chapter_id": CHAPTER})
                assert response.status_code == 200
                session_id = response.json()["session_id"]
                for _ in range(41):
                    response = await client.post(TURN, json={
                        "session_id": session_id, "player_input": "주변 사람들의 말을 듣는다",
                    })
                    assert response.status_code == 200
                    assert "narrative_stage" not in response.json()

    asyncio.run(run())
    contexts = [context for _, context in gm.calls]
    assert "1789년 5월 4일" in contexts[0]["opening_narrative"]
    assert contexts[1]["opening_narrative"] is None
    assignments = [
        (1, 2, "setup"), (2, 4, "setup"),
        (3, 7, "development"), (4, 10, "development"),
        (5, 13, "development"), (6, 16, "development"),
        (7, 20, "crisis"), (8, 24, "crisis"), (9, 28, "crisis"),
        (10, 34, "climax"), (11, 38, "resolution"), (12, 42, "resolution"),
    ]
    first_turn = 1
    for sequence, last_turn, stage in assignments:
        for result_turn in range(max(2, first_turn), last_turn + 1):
            context = contexts[result_turn - 2]
            assert context["turn"] == result_turn - 1
            assert context["result_turn"] == result_turn
            assert context["max_turn"] == 42
            assert context["narrative_stage"] == stage
            assert context["focus_source_sequence"] == sequence
            assert len(context["historical_sources"]) <= 3
            assert any(source["sequence"] == sequence and source["stage"] == stage
                       for source in context["historical_sources"])
        first_turn = last_turn + 1
