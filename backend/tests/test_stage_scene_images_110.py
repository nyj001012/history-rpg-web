from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import config, main
from app.application.historical_sources import HistoricalSourceWindow
from app.config import SceneImageSettings
from test_game_api import CHAPTER, START, FakeGMTransport, decision, start, turn
from test_scene_images_api import COOKIE, Generator, app_with, database, empty_database, finished, image_record


STAGE_ENTRIES = [1] * 4 + [5] * 12 + [17] * 12 + [29] * 6 + [35] * 7 + [42]


def scripted_turns():
    return [
        decision(scene_id=3 if number == 2 else 2, narrative=f"혁명 진행 {number}")
        for number in range(2, 43)
    ]


def test_revolution_reuses_image_across_sources_and_changes_it_at_stage_boundary(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    gm = FakeGMTransport(*scripted_turns())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        responses = [opening] + [turn(client, opening["session_id"]) for _ in range(41)]
    assert [r["scene_entry_turn"] for r in responses] == STAGE_ENTRIES
    assert [r["scene_image"]["entry_turn"] for r in responses] == STAGE_ENTRIES
    assert responses[1]["scene_id"] != responses[2]["scene_id"]
    assert responses[3]["scene_id"] == responses[4]["scene_id"]
    assert responses[-1]["ending_scene_entry_turn"] == 42


def test_missing_stage_keeps_revolution_image_and_uses_scene_fallback_for_other_chapter(monkeypatch):
    async def missing_sources(*args, **kwargs):
        return HistoricalSourceWindow()

    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setattr(main, "turn_sources", missing_sources)
    monkeypatch.setitem(main.CHAPTERS, "test_without_stage", replace(
        main.CHAPTERS[CHAPTER], chapter_id="test_without_stage",
    ))
    gm = FakeGMTransport(decision(), decision())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        revolution = start(client)
        assert turn(client, revolution["session_id"])["scene_entry_turn"] == 1
        other = client.post(START, json={"chapter_id": "test_without_stage"}).json()
        assert turn(client, other["session_id"])["scene_entry_turn"] == 2


def test_missing_focus_inside_development_does_not_reset_image_stage(monkeypatch):
    real_turn_sources = main.turn_sources

    async def briefly_missing_sources(store, chapter, current_turn, **kwargs):
        if current_turn == 6:
            return HistoricalSourceWindow()
        return await real_turn_sources(store, chapter, current_turn, **kwargs)

    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setattr(main, "turn_sources", briefly_missing_sources)
    gm = FakeGMTransport(*scripted_turns())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        results = [turn(client, opening["session_id"]) for _ in range(12)]
    assert [result["scene_entry_turn"] for result in results] == STAGE_ENTRIES[1:13]


def test_ending_takes_priority_when_stage_changes(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    gm = FakeGMTransport(*[decision()] * 3, decision(ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        responses = [turn(client, opening["session_id"]) for _ in range(4)]
    assert [response["scene_entry_turn"] for response in responses] == [1, 1, 1, 5]
    assert responses[-1]["ending_scene_entry_turn"] == 5


@pytest.mark.parametrize("previous_record", [False, True], ids=["current", "previous"])
def test_stage_image_entries_survive_restart_and_match_saved_history(database, monkeypatch, previous_record):
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "")
    generator = Generator()
    decisions = scripted_turns()
    with TestClient(app_with(generator, turns=decisions[:6])) as client:
        opening = start(client)
        session = opening["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        for _ in range(6):
            response = turn(client, session)
        assert response["scene_entry_turn"] == 5
        assert finished(client, session, 5)["status"] == "ready"
        saved = client.post("/api/game/save", json={"session_id": session, "turn": 7})
        assert saved.status_code == 200
        save_row = database.progress_saves.find_one({"playthrough_id": session})
        assert [item["scene_entry_turn"] for item in save_row["snapshot"]["history"]] == STAGE_ENTRIES[:7]
        assert all(item["image_id"] for item in save_row["snapshot"]["history"])
        guest = client.cookies.get(COOKIE)

    if previous_record:
        database.playthroughs.update_one(
            {"playthrough_id": session},
            {"$unset": {"state.image_stage": "", "state.scene_entry_turn": "",
                        "turn_history.$[].scene_entry_turn": ""}},
        )

    with TestClient(app_with(generator, turns=decisions[6:]), cookies={COOKIE: guest}) as client:
        for expected in STAGE_ENTRIES[7:]:
            response = turn(client, session)
            assert response["scene_entry_turn"] == expected
        for entry in sorted(set(STAGE_ENTRIES)):
            assert finished(client, session, entry)["status"] == "ready"
        jobs = image_record(database, session)["jobs"]
        assert set(jobs) == {str(entry) for entry in STAGE_ENTRIES}
        history = database.clear_endings.find_one({"playthrough_id": session})["snapshot"]["history"]
        assert [item["scene_entry_turn"] for item in history] == STAGE_ENTRIES
        ending = client.get("/api/game/endings").json()["items"][0]
        assert ending["scene_image"]["entry_turn"] == 42
    assert len(generator.calls) == 6


def test_image_request_defaults_and_environment_override(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(config, "DEFAULT_ENV_PATH", env_file)
    monkeypatch.delenv("SCENE_IMAGE_REQUEST_LIMIT", raising=False)
    assert SceneImageSettings().request_limit == 6
    assert SceneImageSettings.from_environment().request_limit == 6
    env_file.write_text("SCENE_IMAGE_REQUEST_LIMIT=2\n")
    assert SceneImageSettings.from_environment().request_limit == 2
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "0")
    assert SceneImageSettings.from_environment().request_limit == 0
