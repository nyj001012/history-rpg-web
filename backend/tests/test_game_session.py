from fastapi.testclient import TestClient

from app.main import create_app


def test_game_session_can_start_and_finish_without_gemini(monkeypatch, publish_assets):
    publish_assets("ch1_revolution_scene_01", "ch1_revolution_scene_08")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with TestClient(create_app()) as client:
        start = client.post("/api/game/start", json={"chapter_id": "ch1_revolution"})
        assert start.status_code == 200
        opening = start.json()
        assert (opening["turn"], opening["current_trust"], opening["asset_key"]) == (
            1, 50, "ch1_revolution_scene_01"
        )

        action = {"session_id": opening["session_id"], "player_input": "광장을 살핀다"}
        for expected_turn in range(2, 21):
            response = client.post("/api/game/turn", json=action)
            assert response.status_code == 200
            result = response.json()
            assert (result["turn"], result["current_trust"], result["asset_key"]) == (
                expected_turn, 50, "ch1_revolution_scene_08"
            )
            expected_ending = "turn_limit_reached" if expected_turn == 20 else None
            assert result["ending"] == expected_ending

        assert client.post("/api/game/turn", json=action).status_code == 409


def test_be_asset_01_registration_and_fallback_priority(asset_registry, publish_assets, tmp_path):
    from app.domain.session.scene_assets import record_asset_generation_result, resolve_asset_key

    chapter = "ch1_revolution"
    requested = f"{chapter}_scene_02"
    chapter_fallback = f"{chapter}_scene_08"
    opening = f"{chapter}_scene_01"
    global_slot = "default_scene_02"
    publish_assets(chapter_fallback, opening, global_slot)

    record_asset_generation_result(requested, None)
    assert requested not in asset_registry
    record_asset_generation_result(requested, tmp_path / f"{requested}.png")
    assert requested not in asset_registry
    assert resolve_asset_key(chapter, 2) == chapter_fallback
    assert resolve_asset_key(chapter, 2, asset_registry - {chapter_fallback}) == opening
    assert resolve_asset_key(chapter, 2, asset_registry - {chapter_fallback, opening}) == global_slot
    assert resolve_asset_key(chapter, 2, set()) == "default_scene_08"

    publish_assets(requested)
    record_asset_generation_result(requested, None)
    assert requested in asset_registry
    assert resolve_asset_key(chapter, 2) == requested
