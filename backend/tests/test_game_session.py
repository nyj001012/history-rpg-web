from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.domain.chapter.constants import CHAPTERS
from app.domain.session.game_session import GameSession, default_opening
from app.domain.session.scene_assets import build_asset_key, resolve_asset_key
from app.main import create_app
from app.schemas.gm import GMDecision


def test_game_session_can_start_and_finish_without_provider(publish_assets):
    publish_assets("ch1_revolution_scene_01", "ch1_revolution_scene_08")
    with TestClient(create_app()) as client:
        start = client.post("/api/game/start", json={"chapter_id": "ch1_revolution"})
        assert start.status_code == 200
        opening = start.json()
        assert (opening["turn"], opening["current_trust"], opening["asset_key"]) == (
            1, 50, "ch1_revolution_scene_01"
        )

        action = {"session_id": opening["session_id"], "player_input": "광장을 살핀다"}
        for expected_turn in range(2, 43):
            response = client.post("/api/game/turn", json=action)
            assert response.status_code == 200
            result = response.json()
            assert (result["turn"], result["current_trust"], result["asset_key"]) == (
                expected_turn, 50, "ch1_revolution_scene_08"
            )
            expected_ending = "ending_survivor" if expected_turn == 42 else None
            assert result["ending"] == expected_ending

        assert client.post("/api/game/turn", json=action).status_code == 409


@pytest.mark.parametrize(
    ("tendencies", "delta", "score", "ending"),
    [
        (("radical", "radical", "madness", "radical"), (0, 0, 25), 65, "ending_madness"),
        (("radical", "radical", "madness", "radical", "madness", "radical", "radical"),
         (0, 0, 25), 64, "ending_triumph_radical"),
        (("madness", "madness", "radical", "moderate", "madness", "radical", "moderate"),
         (10, 0, 25), 45, "ending_madness"),
        (("madness", "madness", "moderate", "moderate"), (10, 0, 25), 30, "ending_madness"),
        (("madness", "madness", "radical", "radical", "moderate"), (10, 0, 25), 43, "ending_survivor"),
        (("radical",), (0, 0, 25), 50, "ending_triumph_radical"),
        (("radical",), (-1, 0, 25), 50, "ending_survivor"),
        (("radical",), (0, 0, 24), 50, "ending_survivor"),
        (("moderate",), (10, 0, 0), 0, "ending_reform_moderate"),
        (("moderate",), (9, 0, 0), 0, "ending_survivor"),
        (("moderate", "radical"), (10, 0, 25), 33, "ending_survivor"),
        (("moderate",), (-1, 30, -1), 0, "ending_opportunist"),
        (("moderate",), (0, 30, 0), 0, "ending_survivor"),
        (("moderate",), (-1, 29, 0), 0, "ending_survivor"),
        (("moderate",), (-16, 0, 0), 0, "ending_exile"),
        (("moderate",), (-15, 0, -1), 0, "ending_exile"),
        (("moderate",), (-15, 0, 0), 0, "ending_survivor"),
    ],
)
def test_completed_run_uses_final_stats_and_confirmed_tendencies(tendencies, delta, score, ending):
    chapter = replace(CHAPTERS["ch1_revolution"], max_turn=len(tendencies) + 1)
    opening = default_opening(chapter)
    opening = opening.model_copy(update={"stats": opening.stats.model_copy(update={"wealth": 45, "influence": 40})})
    session = GameSession("ending-test", chapter, opening)
    for tendency in tendencies[:-1]:
        response = session.apply_decision(
            "행동", GMDecision(narrative="결과", tendency=tendency, trust_delta=0, scene_id=1),
        )
        assert response.ending is None
    trust, wealth, influence = delta
    response = session.apply_decision("마지막 행동", GMDecision(
        narrative="마지막 결과", tendency=tendencies[-1], scene_id=1, ending="gm_ending",
        trust_delta=trust, wealth_delta=wealth - 10, influence_delta=influence - 5,
    ))
    assert (response.ending, session.ending) == (ending, ending)
    assert response.report.madness_score == score


@pytest.mark.parametrize(("limit", "depleted", "expected"), [
    (4, False, "gm_ending"),
    (3, True, "trust_depleted"),
    (4, True, "trust_depleted"),
])
def test_trust_depletion_takes_priority_over_gm_and_completion(limit, depleted, expected):
    chapter = replace(CHAPTERS["ch1_revolution"], max_turn=limit)
    session = GameSession("ending-test", chapter)
    session.apply_decision("첫 행동", GMDecision(
        narrative="결과", tendency="madness", trust_delta=-30, scene_id=1,
    ))
    response = session.apply_decision("다음 행동", GMDecision(
        narrative="결과", tendency="madness", trust_delta=-20 if depleted else 0,
        scene_id=1, ending="gm_ending",
    ))
    assert response.ending == expected


def test_be_asset_01_registration_and_fallback_priority(asset_registry, publish_assets, tmp_path):
    from app.domain.session.scene_assets import record_asset_generation_result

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


@pytest.mark.parametrize(
    ("variant", "suffix"), [(None, ""), (" \t\n", ""), ("commoner_2", "_commoner_2")]
)
def test_build_asset_key_handles_optional_variant(variant, suffix):
    assert build_asset_key("ch1_revolution", 4, variant) == f"ch1_revolution_scene_04{suffix}"


@pytest.mark.parametrize(("scene_id", "variant"), [(4, "commoner"), (5, "madness")])
def test_resolve_asset_key_prefers_registered_variant(publish_assets, scene_id, variant):
    chapter = "ch1_revolution"
    base_key = f"{chapter}_scene_{scene_id:02d}"
    variant_key = f"{base_key}_{variant}"
    publish_assets(base_key, variant_key)

    assert resolve_asset_key(chapter, scene_id, variant=variant) == variant_key


@pytest.mark.parametrize("variant", ["madness", "../escape", "bad/name"])
def test_resolve_asset_key_falls_back_for_missing_or_invalid_variant(variant):
    chapter = "ch1_revolution"
    base_key = f"{chapter}_scene_05"
    available_assets = {
        base_key,
        f"{chapter}_scene_08",
        f"{base_key}_../escape",
        f"{base_key}_bad/name",
    }

    assert resolve_asset_key(chapter, 5, available_assets, variant=variant) == base_key


@pytest.mark.parametrize(
    ("tendency", "variant_registered", "expected_suffix"),
    [
        ("madness", True, "_madness"),
        ("madness", False, ""),
        ("moderate", True, ""),
        ("radical", True, ""),
    ],
)
def test_apply_decision_selects_variant_for_madness(
    publish_assets, tendency, variant_registered, expected_suffix
):
    chapter = CHAPTERS["ch1_revolution"]
    session = GameSession("test-session", chapter)
    base_key = "ch1_revolution_scene_05"
    publish_assets(base_key)
    if variant_registered:
        publish_assets(f"{base_key}_madness")
    decision = GMDecision(
        narrative="군중이 잠시 물러납니다.", tendency=tendency, trust_delta=0, scene_id=5
    )

    response = session.apply_decision("광장을 살핀다", decision)
    assert response.asset_key == f"{base_key}{expected_suffix}"


def test_report_snapshots_survive_history_rotation_and_forced_ending():
    sessions = [GameSession(key, CHAPTERS["ch1_revolution"]) for key in ("a", "b")]
    for session in sessions:
        session.opening_response().report.persona.clear()
    for i in range(41):
        for session, tendency in zip(sessions, ("moderate", "madness"), strict=True):
            result = session.apply_decision("행동", GMDecision(
                narrative="장면", tendency=tendency, trust_delta=0, wealth_delta=1, scene_id=1
            ))
            result.report.persona.clear()
    for session, score in zip(sessions, (0, 100), strict=True):
        assert session.ending
        assert list(session.reports) == list(range(1, 43))
        assert len(session.recent_history) == 4
        for turn, report in session.reports.items():
            assert report.persona
            assert report.stats.wealth == 34 + turn
            assert report.madness_score == (score if turn > 1 else None)
