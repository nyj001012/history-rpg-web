from fastapi.testclient import TestClient

from app import main
from app.application.gm_turn import GMDecision
from app.infrastructure.session_store import SessionStore
from app.schemas.persona import InitialStats, Opening, PersonaAttribute


async def _opening_transport(_instruction, _context):
    return Opening(
        persona=[PersonaAttribute(key="신분", value="파리 시민")],
        stats=InitialStats(trust=50, wealth=35, influence=35),
        narrative="1789년 5월 4일 파리, 삼부회 개회를 앞두고 거리가 술렁입니다.",
        choices=["광장으로 나간다", "소식을 듣는다"],
        scene_id=1,
    ).model_dump_json()


async def _turn_transport(_instruction, _context):
    return GMDecision(
        narrative="사람들이 삼부회 표결 방식을 두고 격렬히 논쟁합니다.",
        tendency="moderate",
        trust_delta=2,
        scene_id=4,
        choices=["의견을 보탠다"],
    ).model_dump_json()


def test_source_progress_returned_on_start_and_turns():
    app = main.create_app(opening_transport=_opening_transport, gm_transport=_turn_transport)
    with TestClient(app) as client:
        start = client.post("/api/game/start", json={"chapter_id": "ch1_revolution"})
        assert start.status_code == 200
        start_body = start.json()
        assert start_body["source_progress"] == {
            "sequence": 1,
            "total": 12,
            "title": "베르사유 삼부회 소집과 표결 방식 분쟁",
        }

        session_id = start_body["session_id"]
        turn2 = client.post("/api/game/turn", json={"session_id": session_id, "player_input": "소식을 듣는다"})
        assert turn2.status_code == 200
        assert turn2.json()["source_progress"] == {
            "sequence": 1,
            "total": 12,
            "title": "베르사유 삼부회 소집과 표결 방식 분쟁",
        }

        turn3 = client.post("/api/game/turn", json={"session_id": session_id, "player_input": "베르사유 소식을 살핀다"})
        assert turn3.status_code == 200
        assert turn3.json()["source_progress"] == {
            "sequence": 2,
            "total": 12,
            "title": "국민의회 결성과 테니스 코트의 서약",
        }


def test_source_progress_returned_on_savepoint_resume():
    app = main.create_app(opening_transport=_opening_transport, gm_transport=_turn_transport)
    with TestClient(app) as client:
        start = client.post("/api/game/start", json={"chapter_id": "ch1_revolution"})
        session_id = start.json()["session_id"]
        client.post("/api/game/turn", json={"session_id": session_id, "player_input": "소식을 듣는다"})
        turn3 = client.post("/api/game/turn", json={"session_id": session_id, "player_input": "다음으로"})
        saved = client.post("/api/game/save", json={"session_id": session_id, "turn": turn3.json()["turn"]})
        assert saved.status_code == 200

        resumed = client.get("/api/game/chapters/ch1_revolution/savepoint")
        assert resumed.status_code == 200
        body = resumed.json()
        assert body["status"] == "loaded"
        assert body["session"]["source_progress"] == {
            "sequence": 2,
            "total": 12,
            "title": "국민의회 결성과 테니스 코트의 서약",
        }
