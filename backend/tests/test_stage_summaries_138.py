import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.application.stage_summary import StageSummarizer
from app.domain.session.game_session import GameSession
from app.schemas.gm import GMDecision
from test_game_api import CHAPTER, FakeGMTransport, decision, start, turn
from test_game_resume import resume, save_position
from test_issue94_game_save import fail_writes
from test_scene_images_api import COOKIE, empty_database


STAGE_RANGES = [
    ("setup", 2, 4),
    ("development", 5, 16),
    ("crisis", 17, 28),
    ("climax", 29, 34),
    ("resolution", 35, 42),
]


def scripted_gm(first=2, last=42, ending=None):
    return FakeGMTransport(*(
        decision(narrative=f"{number}턴에 시민들이 모였다", ending=ending if number == last else None)
        for number in range(first, last + 1)
    ))


def play_through(client, session_id, first, last):
    for number in range(first, last + 1):
        response = turn(client, session_id, f"{number}턴의 호소")
        assert response["turn"] == number
        assert "stage_summaries" not in response
    return response


def summary_ranges(summaries):
    return [(item["stage"], item["from_turn"], item["to_turn"]) for item in summaries]


def test_all_five_stages_are_summarized_once_and_archived(empty_database):
    gm = scripted_gm()
    summarizer = FakeGMTransport(*(
        {"summary": f"{stage} 막에서 시민들을 설득했다."} for stage, _, _ in STAGE_RANGES
    ))
    server = main.create_app(gm_transport=gm, stage_summary_transport=summarizer)
    with TestClient(server) as client:
        session_id = start(client)["session_id"]
        key = {"playthrough_id": session_id}
        play_through(client, session_id, 2, 5)
        first = empty_database.playthroughs.find_one(key)["stage_summaries"]
        assert summary_ranges(first) == STAGE_RANGES[:1]
        play_through(client, session_id, 6, 16)
        assert empty_database.playthroughs.find_one(key)["stage_summaries"] == first
        final_turn = play_through(client, session_id, 17, 42)
        assert final_turn["ending"] is not None

    summaries = empty_database.playthroughs.find_one(key)["stage_summaries"]
    assert summary_ranges(summaries) == STAGE_RANGES
    assert [item["summary"] for item in summaries] == [
        f"{stage} 막에서 시민들을 설득했다." for stage, _, _ in STAGE_RANGES
    ]
    assert empty_database.clear_endings.find_one(key)["snapshot"]["stage_summaries"] == summaries
    for (_, context), (_, first_turn, last_turn) in zip(summarizer.calls, STAGE_RANGES, strict=True):
        assert [record["turn"] for record in context["history"]] == list(range(first_turn, last_turn + 1))
    assert all("stage_summaries" not in context for _, context in gm.calls)


@pytest.mark.parametrize("mode", ["unconfigured", "failed", "timed_out", "invalid"])
def test_turn_still_archives_a_deterministic_summary_on_the_stage_boundary(monkeypatch, mode):
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "0.01")

    async def generate(*args):
        if mode == "timed_out":
            await asyncio.sleep(60)
        if mode == "failed":
            raise RuntimeError("provider error")
        return '{"summary":" "}'

    archived = []
    for _ in range(2):
        server = main.create_app(
            gm_transport=scripted_gm(last=5, ending="test_ending"),
            stage_summary_transport=None if mode == "unconfigured" else generate,
        )
        with TestClient(server) as client:
            session_id = start(client)["session_id"]
            result = play_through(client, session_id, 2, 5)
            assert result["ending"] == "test_ending"
            snapshots = server.state.game_sessions._endings
            summaries = snapshots[session_id].model_dump()["stage_summaries"]
            assert summary_ranges(summaries) == [("setup", 2, 4), ("development", 5, 5)]
            assert "4턴의 호소" in summaries[0]["summary"]
            assert "4턴에 시민들이 모였다" in summaries[0]["summary"]
            assert "5턴의 호소" in summaries[1]["summary"]
            assert "5턴에 시민들이 모였다" in summaries[1]["summary"]
            archived.append(summaries)
    assert archived[0] == archived[1]


def test_configured_openai_compatible_transport_requests_a_stage_summary(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    requests = []
    summary = "플레이어의 호소를 듣고 시민들이 모였다."

    detail = {
        "ending_title": "호소의 결실",
        "epilogue": "시민들은 플레이어의 호소에 응답했다.",
        "real_history_diff": "사료의 집회와 달리 게임에서는 플레이어가 시민을 모았다.",
    }

    def respond(request):
        requests.append(request)
        expected = {"summary": summary} if len(requests) == 1 else detail
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(expected)}}],
        })

    monkeypatch.setattr(main, "create_openai_compatible_client", lambda settings: httpx.AsyncClient(
        base_url=settings.base_url, transport=httpx.MockTransport(respond),
    ))
    server = main.create_app(
        gm_transport=scripted_gm(last=4, ending="test_ending"),
        opening_transport=FakeGMTransport(RuntimeError("opening unavailable")),
    )
    with TestClient(server) as client:
        session_id = start(client)["session_id"]
        result = play_through(client, session_id, 2, 4)
        assert result["ending"] == "test_ending"
        assert result["ending_detail"] == detail
        archived = server.state.game_sessions._endings[session_id]
        assert [item.summary for item in archived.stage_summaries] == [summary]

    request, ending_request = requests
    assert request.url.path.endswith("/chat/completions")
    body = json.loads(request.content)
    assert body["model"] == "test-model"
    assert body["response_format"] == {"type": "json_object"}
    assert '"required": ["summary"]' in body["messages"][0]["content"]
    assert json.loads(body["messages"][1]["content"])["stage"] == "setup"

    ending_payload = json.loads(ending_request.content)
    ending_context = json.loads(ending_payload["messages"][1]["content"])
    assert all(key in ending_payload["messages"][0]["content"] for key in detail)
    assert ending_context["ending_code"] == "test_ending"
    assert ending_context["chapter_id"] == CHAPTER
    assert ending_context["stage_summaries"][0]["summary"] == summary
    assert ending_context["persona"] == result["persona"]
    assert ending_context["stats"] == result["stats"]
    assert ending_context["historical_sources"]


def test_cancelled_summary_leaves_the_turn_available_to_retry():
    async def exercise():
        started = asyncio.Event()

        async def waiting_transport(*args):
            started.set()
            await asyncio.Future()

        session = GameSession("session", main.CHAPTERS["ch1_revolution"])
        ending = GMDecision.model_validate(decision(ending="test_ending"))
        summarizer = StageSummarizer(waiting_transport, timeout_seconds=1)
        attempt = asyncio.create_task(summarizer.apply_turn(
            session, "시민을 돕는다", ending, is_fallback=False, narrative_stage="setup",
        ))
        await asyncio.wait_for(started.wait(), 1)
        attempt.cancel()
        with pytest.raises(asyncio.CancelledError):
            await attempt
        assert session.turn == 1
        assert session.ending is None
        assert session.stage_summaries == []

        retry = StageSummarizer(None, timeout_seconds=1)
        result = await retry.apply_turn(
            session, "시민을 돕는다", ending, is_fallback=False, narrative_stage="setup",
        )
        assert result.ending == "test_ending"
        assert session.stage_summaries[0].to_turn == 2

    asyncio.run(exercise())


@pytest.mark.parametrize("previous_record", [False, True])
def test_savepoint_restores_its_stage_summaries_after_restart(empty_database, previous_record):
    server = main.create_app(gm_transport=scripted_gm(last=17))
    with TestClient(server) as client:
        session_id = start(client)["session_id"]
        key = {"playthrough_id": session_id}
        saved = play_through(client, session_id, 2, 6)
        save_position(client, saved)
        saved_summaries = empty_database.progress_saves.find_one(key)["snapshot"]["stage_summaries"]
        assert summary_ranges(saved_summaries) == STAGE_RANGES[:1]
        play_through(client, session_id, 7, 17)
        assert summary_ranges(empty_database.playthroughs.find_one(key)["stage_summaries"]) == STAGE_RANGES[:2]
        guest = client.cookies.get(COOKIE)

    if previous_record:
        empty_database.playthroughs.update_one(key, {"$unset": {"stage_summaries": ""}})
        empty_database.progress_saves.update_one(key, {"$unset": {"snapshot.stage_summaries": ""}})
        saved_summaries = []

    server = main.create_app(gm_transport=scripted_gm(first=7, last=17))
    with TestClient(server, cookies={COOKIE: guest}) as client:
        assert resume(client)["saved_turn"] == 6
        assert empty_database.playthroughs.find_one(key)["stage_summaries"] == saved_summaries
        play_through(client, session_id, 7, 17)

    restored = empty_database.playthroughs.find_one(key)["stage_summaries"]
    assert restored[:len(saved_summaries)] == saved_summaries
    assert summary_ranges(restored) == (
        STAGE_RANGES[1:2] if previous_record else STAGE_RANGES[:2]
    )


def test_previous_ending_archive_can_finish_pending_cleanup(empty_database, monkeypatch):
    server = main.create_app(gm_transport=scripted_gm(last=2, ending="test_ending"))
    with TestClient(server) as client:
        opening = start(client)
        key = {"playthrough_id": opening["session_id"]}
        save_position(client, opening)
        with monkeypatch.context() as patch:
            fail_writes(patch, "progress_saves", methods=("delete_one",))
            ending = turn(client, opening["session_id"])
            assert ending["save"]["stage"] == "cleanup"

        empty_database.playthroughs.update_one(key, {"$unset": {
            "stage_summaries": "", "ending_archive_intent.stage_summaries": "",
        }})
        empty_database.clear_endings.update_one(key, {"$unset": {"snapshot.stage_summaries": ""}})
        archive = empty_database.clear_endings.find_one(key)
        assert empty_database.progress_saves.find_one(key) is not None

        client.portal.call(server.state.game_sessions.recover_pending_endings, datetime.now(UTC))
        assert empty_database.clear_endings.find_one(key) == archive
        assert empty_database.progress_saves.find_one(key) is None
        assert "pending_ending_archive" not in empty_database.playthroughs.find_one(key)
