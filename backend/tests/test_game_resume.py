import asyncio
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event

import pytest
from fastapi.testclient import TestClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import AutoReconnect

from app import main
from app.domain.session.game_session import GameSession
from app.infrastructure.mongo_session_store import MongoSessionStore, _play_log, _session_state
from app.schemas.gm import GMDecision
from test_game_api import CHAPTER, TURN, FakeGMTransport, decision, start, turn
from test_scene_images_api import COOKIE, PNG, Generator, app_with, database, empty_database, finished


RESUME = f"/api/game/chapters/{CHAPTER}/savepoint"
SAVE = "/api/game/save"


def save_position(client, position):
    response = client.post(SAVE, json={
        "session_id": position["session_id"], "turn": position["turn"],
    })
    assert response.status_code == 200


def resume(client):
    response = client.get(RESUME)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert "set-cookie" not in response.headers
    return response.json()


def assert_checkpoint(restored, saved):
    assert restored["status"] == "loaded"
    assert restored["saved_turn"] == saved["turn"]
    for field in (
        "session_id", "chapter_id", "turn", "max_turn", "persona", "stats",
        "report", "scene_id", "scene_entry_turn", "asset_key", "narrative", "choices",
    ):
        assert restored["session"][field] == saved[field]


def exercise_rewind(client):
    assert resume(client) == {"status": "no_save"}
    opening = start(client)
    session_id = opening["session_id"]
    saved = turn(client, session_id, "저장할 선택")
    save_position(client, saved)
    abandoned = turn(client, session_id, "되돌릴 선택")
    assert abandoned["turn"] == 3
    assert abandoned["stats"] != saved["stats"]

    restored = resume(client)
    assert_checkpoint(restored, saved)
    assert [item["player_input"] for item in restored["history"]] == [None, "저장할 선택"]
    assert resume(client) == restored

    replacement = turn(client, session_id, "다시 고른 선택")
    assert replacement["turn"] == 3
    assert replacement["current_trust"] == saved["current_trust"] + 1
    save_position(client, replacement)
    assert [item["player_input"] for item in resume(client)["history"]] == [
        None, "저장할 선택", "다시 고른 선택",
    ]
    return session_id


def rewind_transport():
    return FakeGMTransport(
        decision(trust_delta=3, narrative="저장한 장면"),
        decision(trust_delta=-8, tendency="radical", narrative="되돌릴 장면"),
        decision(trust_delta=1, narrative="새로 선택한 장면"),
    )


def test_memory_resume_rewinds_and_replaces_the_unsaved_turn(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    with TestClient(main.create_app(gm_transport=rewind_transport())) as client:
        exercise_rewind(client)


def test_mongo_resume_rewinds_state_and_replaces_the_unsaved_turn(empty_database):
    with TestClient(main.create_app(gm_transport=rewind_transport())) as client:
        session_id = exercise_rewind(client)

    row = empty_database.playthroughs.find_one({"playthrough_id": session_id})
    assert row["state"]["turn"] == 3
    assert [log["player_input"] for log in row["turn_history"]] == ["저장할 선택", "다시 고른 선택"]
    slot = empty_database.progress_saves.find_one({"playthrough_id": session_id})
    assert slot["snapshot"]["history"][1]["player_input"] == "다시 고른 선택"


@pytest.mark.parametrize("turn_limit", [20, 42])
def test_mongo_checkpoint_mapping_restores_the_saved_branch(turn_limit):
    chapter = replace(main.CHAPTERS[CHAPTER], max_turn=turn_limit)
    game = GameSession("test-round", chapter)
    result = GMDecision.model_validate(decision(trust_delta=2))
    game.apply_decision("저장한 행동", result)
    checkpoint = game.snapshot(game.turn, game.confirmed_history)
    game.apply_decision("저장하지 않은 행동", result)
    now = datetime.now(UTC)
    state = _session_state(game)
    if turn_limit == 20:
        del state["max_turn"]
    row = {
        "playthrough_id": game.session_id, "user_id": "owner", "chapter_id": CHAPTER,
        "status": "active", "state": state, "started_at": now, "updated_at": now,
        "turn_history": [_play_log(record, now).model_dump() for record in game.confirmed_history],
    }
    store = MongoSessionStore(defaultdict(object))
    restored, records, logs = asyncio.run(store._restore_resume_checkpoint(row, {
        "turn": checkpoint.turn, "snapshot": checkpoint.model_dump(), "image_stage": game.image_stage,
    }))
    assert restored.max_turn == turn_limit
    assert restored.stats == checkpoint.stats
    assert [(record.turn, record.player_input) for record in records] == [(2, "저장한 행동")]
    assert logs[0].created_at == now
    next_turn = restored.apply_decision("대체 행동", result)
    assert next_turn.turn == 3
    assert next_turn.current_trust == checkpoint.current_trust + 2


def test_resume_does_not_expose_another_guests_save(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    gm = FakeGMTransport(decision())
    with TestClient(main.create_app(gm_transport=gm)) as owner:
        first = start(owner)
        saved = turn(owner, first["session_id"])
        save_position(owner, saved)
        token = owner.cookies.get(COOKIE)
        owner.cookies.clear()
        assert resume(owner) == {"status": "no_save"}
        start(owner)
        assert resume(owner) == {"status": "no_save"}
        owner.cookies.clear()
        owner.cookies.set(COOKIE, token)
        assert_checkpoint(resume(owner), saved)

        unsupported = owner.get("/api/game/chapters/unknown/savepoint")
        assert unsupported.status_code == 404
        assert unsupported.json() == {"detail": "chapter_not_found"}


def test_mongo_previous_20_turn_round_resumes_with_previous_logs(empty_database, monkeypatch):
    chapter = main.CHAPTERS[CHAPTER]
    monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(chapter, max_turn=20))
    with TestClient(main.create_app()) as client:
        opening = start(client)
        session_id = opening["session_id"]
        for number in range(2, 19):
            saved = turn(client, session_id, f"행동 {number}")
        save_position(client, saved)
        assert turn(client, session_id, "되돌릴 19턴")["turn"] == 19

        key = {"playthrough_id": session_id}
        row = empty_database.playthroughs.find_one(key)
        empty_database.play_logs.insert_many(row["turn_history"])
        empty_database.playthroughs.update_one(key, {
            "$unset": {
                "state.max_turn": "", "state.opening.max_turn": "", "turn_history": "", "scene_images": "",
            },
        })
        empty_database.progress_saves.update_one(key, {"$unset": {"image_stage": ""}})
        monkeypatch.setitem(main.CHAPTERS, CHAPTER, chapter)

        restored = resume(client)
        assert_checkpoint(restored, saved)
        assert restored["session"]["max_turn"] == 20
        assert restored["session"]["scene_image"] is None
        assert restored["session"]["scene_images"] == []
        assert turn(client, session_id, "새로운 19턴")["turn"] == 19
        ending = turn(client, session_id, "마지막 20턴")
        assert (ending["turn"], ending["ending"]) == (20, "turn_limit_reached")
        assert resume(client) == {"status": "no_save"}


def test_mongo_resume_restores_every_saved_scene_image_and_removes_later_scene(database, seed_image_stages):
    seed_image_stages(database, {2: "development", 3: "crisis"})
    with TestClient(app_with(Generator(), turns=(decision(), decision()))) as client:
        opening = start(client)
        session_id = opening["session_id"]
        opening_image = finished(client, session_id, opening["scene_entry_turn"])
        saved = turn(client, session_id, "저장한 장면")
        saved_image = finished(client, session_id, saved["scene_entry_turn"])
        assert opening_image["status"] == saved_image["status"] == "ready"
        assert opening_image["entry_turn"] < saved_image["entry_turn"]
        save_position(client, saved)
        later = turn(client, session_id, "되돌릴 장면")
        key = {"playthrough_id": session_id}
        before = database.playthroughs.find_one(key)
        assert str(later["scene_entry_turn"]) in before["scene_images"]["jobs"]
        assert later["scene_entry_turn"] > saved["scene_entry_turn"]

        checkpoint = database.progress_saves.find_one(key)
        restored = resume(client)
        assert_checkpoint(restored, saved)
        assert restored["session"]["scene_image"] == saved_image
        assert restored["session"]["scene_images"] == [opening_image, saved_image]
        for image, narrative in ((opening_image, opening["narrative"]), (saved_image, saved["narrative"])):
            assert restored["history"][image["entry_turn"] - 1]["narrative"] == narrative
            image_response = client.get(image["image_url"])
            assert image_response.status_code == 200
            assert image_response.content == PNG

        row = database.playthroughs.find_one(key)
        assert row["scene_images"]["current_entry_turn"] == saved["scene_entry_turn"]
        assert list(row["scene_images"]["jobs"]) == ["1", str(saved["scene_entry_turn"])]
        assert database.progress_saves.find_one(key) == checkpoint
        image_path = f"/api/game/sessions/{session_id}/scene-images"
        assert client.get(f"{image_path}/{saved['scene_entry_turn']}").status_code == 200
        assert client.get(f"{image_path}/{later['scene_entry_turn']}").status_code == 404


def test_mongo_resume_ignores_an_earlier_ending_but_not_the_same_round(empty_database, monkeypatch):
    chapter = main.CHAPTERS[CHAPTER]
    monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(chapter, max_turn=3))
    with TestClient(main.create_app()) as client:
        opening = start(client)
        first = turn(client, opening["session_id"])
        save_position(client, first)
        old_slot = empty_database.progress_saves.find_one({"playthrough_id": first["session_id"]})
        ending = turn(client, first["session_id"])
        assert ending["ending"] == "turn_limit_reached"
        empty_database.progress_saves.insert_one(old_slot)
        assert resume(client) == {"status": "no_save"}

        second = start(client)
        save_position(client, second)
        assert_checkpoint(resume(client), second)
        assert empty_database.clear_endings.count_documents({"playthrough_id": first["session_id"]}) == 1


def test_mongo_resume_rejects_inconsistent_checkpoint_without_rewinding(empty_database):
    with TestClient(main.create_app()) as client:
        opening = start(client)
        save_position(client, opening)
        later = turn(client, opening["session_id"])
        key = {"playthrough_id": opening["session_id"]}
        empty_database.progress_saves.update_one(key, {"$set": {"snapshot.turn": later["turn"]}})
        response = client.get(RESUME)
        assert response.status_code == 503
        assert response.json() == {"detail": "resume_unavailable"}
        assert empty_database.playthroughs.find_one(key)["state"]["turn"] == later["turn"]


def test_mongo_delayed_turn_cannot_overwrite_replayed_progress(empty_database):
    started, release = Event(), Event()
    gm = FakeGMTransport(decision(narrative="오래된 요청의 응답"))

    async def delayed_gm(instruction, context):
        started.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return await gm(instruction, context)

    with TestClient(main.create_app()) as owner:
        opening = start(owner)
        session_id = opening["session_id"]
        save_position(owner, opening)
        assert turn(owner, session_id, "이전 경로의 2턴")["turn"] == 2
        with (
            TestClient(main.create_app(gm_transport=delayed_gm), cookies={COOKIE: owner.cookies.get(COOKIE)}) as stale,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            pending = executor.submit(stale.post, TURN, json={"session_id": session_id, "player_input": "이전 3턴"})
            try:
                assert started.wait(5)
                assert_checkpoint(resume(owner), opening)
                assert turn(owner, session_id, "새 경로의 2턴")["turn"] == 2
            finally:
                release.set()
            assert pending.result(timeout=10).status_code == 409
    row = empty_database.playthroughs.find_one({"playthrough_id": session_id})
    assert row["state"]["turn"] == 2
    assert [log["player_input"] for log in row["turn_history"]] == ["새 경로의 2턴"]


def test_mongo_lost_rewind_acknowledgment_is_safe_to_retry(empty_database, monkeypatch):
    with TestClient(main.create_app()) as client:
        opening = start(client)
        session_id = opening["session_id"]
        save_position(client, opening)
        assert turn(client, session_id)["turn"] == 2
        update_one = AsyncCollection.update_one
        lost = False

        async def lose_ack(collection, match, update, *args, **kwargs):
            nonlocal lost
            result = await update_one(collection, match, update, *args, **kwargs)
            if collection.name == "playthroughs" and isinstance(update, list):
                if result.matched_count and "rewind_operation" in update[0].get("$set", {}) and not lost:
                    lost = True
                    raise AutoReconnect("missing rewind acknowledgment")
            return result

        monkeypatch.setattr(AsyncCollection, "update_one", lose_ack)
        assert client.get(RESUME).status_code == 503
        assert lost
        assert_checkpoint(resume(client), opening)
        assert turn(client, session_id, "복구 뒤 선택")["turn"] == 2
