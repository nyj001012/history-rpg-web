import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from ..application.gm_turn import GMProviderError, GMTurnContext
from ..config import GeminiSettings
from ..domain.chapter.constants import CHAPTERS
from ..schemas.gm import GMDecision
from ..schemas.persona import Opening
from .gemini_prompts import GM_SYSTEM_INSTRUCTION, OPENING_SYSTEM_INSTRUCTION, serialize_context


GMTransport = Callable[[str, str], Awaitable[str]]
_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


@dataclass(frozen=True)
class GeminiProvider:
    transport: GMTransport
    timeout_seconds: float

    async def generate_opening(self, chapter_id: str, persona_input: str | None) -> Opening:
        context = json.dumps({
            "chapter_id": chapter_id,
            "background": CHAPTERS[chapter_id].opening,
            "persona_input": persona_input,
        }, ensure_ascii=False)
        async with asyncio.timeout(self.timeout_seconds):
            response = await self.transport(OPENING_SYSTEM_INSTRUCTION, context)
        return Opening.model_validate_json(response)

    async def make_decision(self, context: GMTurnContext) -> GMDecision:
        context_json = serialize_context(context)
        try:
            async with asyncio.timeout(self.timeout_seconds):
                response_json = await self.transport(GM_SYSTEM_INSTRUCTION, context_json)
            return GMDecision.model_validate_json(response_json)
        except (
            ValidationError,
            TimeoutError,
            ConnectionError,
            httpx.TransportError,
            errors.APIError,
        ) as error:
            raise _translate_provider_error(error) from error


def _translate_provider_error(error: Exception) -> GMProviderError:
    if isinstance(error, ValidationError):
        return GMProviderError("invalid_output")
    if isinstance(error, errors.APIError):
        if error.code in _TRANSIENT_STATUS:
            return GMProviderError("transient_provider_error")
        return GMProviderError("provider_error", retryable=False)
    return GMProviderError("transport")


def create_gemini_client(settings: GeminiSettings) -> genai.Client:
    return genai.Client(
        vertexai=False,
        api_key=settings.api_key,
        http_options=types.HttpOptions(
            timeout=int(settings.timeout_seconds * 1_000),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def _gemini_response_schema(model: type[Opening] | type[GMDecision]) -> dict[str, object]:
    schema = model.model_json_schema()
    # Gemini에 전달하는 스키마에서는 문자열 길이 제한과 기본값을 제외합니다.
    # 응답을 받으면 Pydantic으로 원래 스키마를 검증합니다.
    for definition in (schema, *schema.get("$defs", {}).values()):
        for prop in definition.get("properties", {}).values():
            prop.pop("minLength", None)
            prop.pop("default", None)
            for alternative in prop.get("anyOf", []):
                alternative.pop("minLength", None)
    return schema


def create_gemini_transport(
    client: genai.Client,
    model: str,
    *,
    opening: bool = False,
    thinking_budget: int | None = None,
) -> GMTransport:
    response_schema = _gemini_response_schema(Opening if opening else GMDecision)
    thinking_config = (
        types.ThinkingConfig(thinking_budget=thinking_budget)
        if thinking_budget is not None
        else None
    )

    async def generate(system_instruction: str, context_json: str) -> str:
        response = await client.aio.models.generate_content(
            model=model,
            contents=context_json,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_json_schema=response_schema,
                max_output_tokens=2048,
                thinking_config=thinking_config,
            ),
        )
        return response.text or ""

    return generate
