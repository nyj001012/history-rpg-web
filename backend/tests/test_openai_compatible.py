import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.application.gm_turn import GMProviderError, GMTurnContext
from app.config import LLMSettings
from app.infrastructure.openai_compatible import (
    OpenAICompatibleProvider,
    create_openai_compatible_client,
    create_openai_compatible_transport,
)
from app.schemas.persona import PersonaAttribute, PlayerStats


def _sample_context() -> GMTurnContext:
    return GMTurnContext(
        chapter_id="ch1_revolution",
        turn=1,
        current_trust=50,
        persona=[PersonaAttribute(key="신분", value="시민")],
        stats=PlayerStats(trust=50, wealth=50, influence=50),
        scene_id=1,
        recent_history=(),
        player_input="광장으로 나간다",
    )


def test_openai_compatible_transport_and_provider_parse_json():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"narrative":"군중이 모입니다.","tendency":"moderate","trust_delta":5,"scene_id":4,"ending":null,"choices":["연설한다"]}\n```'
                        }
                    }
                ]
            },
        )

    settings = LLMSettings(
        provider="openai_compatible",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-test",
        model="deepseek-flash",
        timeout_seconds=10.0,
    )

    async def run():
        async with httpx.AsyncClient(
            base_url=settings.base_url,
            headers={"Authorization": f"Bearer {settings.api_key}"},
            transport=httpx.MockTransport(handler),
        ) as client:
            transport = create_openai_compatible_transport(client, settings.model)
            provider = OpenAICompatibleProvider(transport, settings.timeout_seconds)
            return await provider.make_decision(_sample_context())

    decision = asyncio.run(run())

    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-test"
    body = captured["body"]
    assert body["model"] == "deepseek-flash"
    assert body["response_format"] == {"type": "json_object"}
    assert decision.narrative == "군중이 모입니다."
    assert decision.scene_id == 4


@pytest.mark.parametrize(
    ("status_code", "expected_retryable", "expected_reason"),
    [(429, True, "transient_provider_error"), (503, True, "transient_provider_error"), (401, False, "provider_error")],
)
def test_openai_compatible_translates_http_status_errors(
    status_code, expected_retryable, expected_reason
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": {"message": "fail"}})

    async def run():
        async with httpx.AsyncClient(
            base_url="https://api.deepseek.com/v1",
            transport=httpx.MockTransport(handler),
        ) as client:
            transport = create_openai_compatible_transport(client, "deepseek-flash")
            provider = OpenAICompatibleProvider(transport, 5.0)
            await provider.make_decision(_sample_context())

    with pytest.raises(GMProviderError) as exc_info:
        asyncio.run(run())

    assert exc_info.value.retryable is expected_retryable
    assert str(exc_info.value) == expected_reason


def test_create_app_switches_to_openai_compatible_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.delenv("DB_URI", raising=False)

    with TestClient(main.create_app()) as client:
        assert isinstance(client.app.state.gm_provider, OpenAICompatibleProvider)
        assert isinstance(client.app.state.opening_provider, OpenAICompatibleProvider)


def test_create_openai_compatible_client_sets_base_url_and_bearer():
    settings = LLMSettings(
        provider="openai_compatible",
        base_url="https://api.groq.com/openai/v1",
        api_key="gsk-test",
        model="llama-3.3-70b-versatile",
        timeout_seconds=15.0,
    )
    client = create_openai_compatible_client(settings)
    try:
        assert str(client.base_url).rstrip("/") == "https://api.groq.com/openai/v1"
        assert client.headers["Authorization"] == "Bearer gsk-test"
    finally:
        asyncio.run(client.aclose())


def test_openai_compatible_uses_max_completion_tokens_for_reasoning_models():
    captured_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_body.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"narrative":"군중이 모입니다.","tendency":"moderate","trust_delta":0,"scene_id":1,"ending":null,"choices":[]}'
                        }
                    }
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(
            base_url="https://api.openai.com/v1",
            transport=httpx.MockTransport(handler),
        ) as client:
            transport = create_openai_compatible_transport(client, "gpt-5.4-mini")
            provider = OpenAICompatibleProvider(transport, 10.0)
            return await provider.make_decision(_sample_context())

    decision = asyncio.run(run())

    assert decision.narrative == "군중이 모입니다."
    assert "max_tokens" not in captured_body
    assert captured_body["max_completion_tokens"] == 4096
    assert captured_body["reasoning_effort"] == "low"


def test_gm_decision_clamps_runaway_npc_reaction():
    from app.schemas.gm import GMDecision

    runaway = "이 미친 시국에 빵이라니, 정신이 나갔군! " + ("사겠소, 바게트 하나 주오. " * 10)
    decision = GMDecision(
        narrative="군중이 술렁입니다.",
        tendency="madness",
        trust_delta=-5,
        scene_id=5,
        npc_reaction=runaway,
    )

    assert decision.npc_reaction == "이 미친 시국에 빵이라니, 정신이 나갔군!"
    assert len(decision.npc_reaction) <= 80


def test_gm_decision_squashes_repeated_characters_in_narrative_and_choices():
    from app.schemas.gm import GMDecision

    decision = GMDecision(
        narrative="폭동입니까" + ("아" * 200) + "!",
        tendency="radical",
        trust_delta=-5,
        scene_id=5,
        choices=["만세엣" + ("!" * 200)],
        npc_reaction="어어어" + ("억" * 100),
    )

    assert decision.narrative == "폭동입니까아아아!"
    assert decision.choices == ["만세엣!!!"]
    assert decision.npc_reaction == "어어어억억억"


def test_gm_decision_separates_sentences_with_newlines():
    from app.schemas.gm import GMDecision

    decision = GMDecision(
        narrative="첫 문장입니다.둘째 문장입니다! 셋째 문장입니까? 넷째 문장입니다.",
        tendency="moderate",
        trust_delta=0,
        scene_id=1,
    )

    assert decision.narrative == "첫 문장입니다.\n둘째 문장입니다!\n셋째 문장입니까?\n넷째 문장입니다."
