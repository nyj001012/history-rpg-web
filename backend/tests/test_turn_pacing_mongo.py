from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import main
from test_game_api import CHAPTER, TURN, FakeGMTransport, decision, start, turn
from test_scene_images_api import COOKIE, empty_database


@pytest.mark.parametrize("previous_format", [True, False], ids=["previous-20", "new-42"])
def test_saved_run_keeps_its_turn_limit_across_restart(empty_database, monkeypatch, previous_format):
    chapter = main.CHAPTERS[CHAPTER]
    limit = 20 if previous_format else 42
    checkpoint = 19 if previous_format else 21
    if previous_format:
        monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(chapter, max_turn=20))

    with TestClient(main.create_app()) as client:
        opening = start(client)
        assert opening["max_turn"] == limit
        session_id = opening["session_id"]
        for expected_turn in range(2, checkpoint + 1):
            response = turn(client, session_id, f"행동 {expected_turn}")
            assert response["turn"] == expected_turn
            assert response["ending"] is None
        saved = client.post("/api/game/save", json={"session_id": session_id, "turn": checkpoint})
        assert saved.status_code == 200
        guest = client.cookies.get(COOKIE)

    key = {"playthrough_id": session_id}
    state = empty_database.playthroughs.find_one(key)["state"]
    assert state["max_turn"] == limit
    if previous_format:
        empty_database.playthroughs.update_one(
            key, {"$unset": {"state.max_turn": "", "state.opening.max_turn": ""}},
        )
        monkeypatch.setitem(main.CHAPTERS, CHAPTER, chapter)

    gm = FakeGMTransport(*(decision() for _ in range(checkpoint, limit)))
    with TestClient(main.create_app(gm_transport=gm), cookies={COOKIE: guest}) as client:
        for expected_turn in range(checkpoint + 1, limit + 1):
            response = turn(client, session_id, f"행동 {expected_turn}")
            assert (response["turn"], response["max_turn"]) == (expected_turn, limit)
            assert response["ending"] == ("turn_limit_reached" if expected_turn == limit else None)
        assert response["save"] == {"status": "archived", "operation": "ending"}

    if previous_format:
        context = gm.calls[0][1]
        assert context["focus_source_sequence"] == 11
        assert context["result_turn"] == 20
        empty_database.playthroughs.update_one(key, {"$unset": {"state.max_turn": ""}})
    history = empty_database.clear_endings.find_one(key)["snapshot"]["history"]
    assert [entry["turn"] for entry in history] == list(range(1, limit + 1))
    assert [entry["player_input"] for entry in history[:-1]] == [
        f"행동 {number}" for number in range(2, limit + 1)
    ]
    assert empty_database.progress_saves.find_one(key) is None
    with TestClient(main.create_app(), cookies={COOKIE: guest}) as client:
        response = client.post(TURN, json={"session_id": session_id, "player_input": "다시 행동한다"})
        assert response.status_code == 409


@pytest.mark.parametrize(("stored_limit", "saved_turn"), [(None, 19), (42, 21)])
def test_restore_from_playthrough_document_keeps_the_next_turn_playable(stored_limit, saved_turn):
    import asyncio
    from collections import defaultdict
    from datetime import UTC, datetime

    from app.domain.documents import PlaythroughDocument
    from app.domain.session.game_session import GameSession
    from app.infrastructure.mongo_session_store import MongoSessionStore, _play_log
    from app.schemas.gm import GMDecision

    chapter = main.CHAPTERS[CHAPTER]
    source = GameSession("stored-run", replace(chapter, max_turn=stored_limit or 20))
    report = GMDecision.model_validate(decision())
    for _ in range(saved_turn - 1):
        source.apply_decision("저장된 행동", report)
    now = datetime.now(UTC)
    opening = source.opening_response().model_dump(exclude={"max_turn"})
    state = {
        "turn": saved_turn,
        "stats": source.stats.model_dump(),
        "persona": source.persona,
        "opening": opening,
        "scene_id": source.scene_id,
        "ending": None,
    }
    if stored_limit is not None:
        state["max_turn"] = stored_limit
    document = PlaythroughDocument(
        playthrough_id=source.session_id, user_id="owner", chapter_id=CHAPTER, status="active",
        started_at=now, updated_at=now, state=state,
        turn_history=[_play_log(record, now) for record in source.confirmed_history],
    )

    store = MongoSessionStore(defaultdict(object))
    restored = asyncio.run(store._restore(document))
    response = restored.apply_decision("복원 뒤 선택", report)

    assert response.turn == saved_turn + 1
    assert response.max_turn == (stored_limit or 20)
    assert response.ending == ("turn_limit_reached" if stored_limit is None else None)
    assert response.stats == source.stats
