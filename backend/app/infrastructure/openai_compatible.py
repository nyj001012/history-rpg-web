import asyncio
import json
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from ..application.gm_turn import GMProviderError, GMTurnContext
from ..config import OpenAISettings
from ..domain.chapter.constants import CHAPTERS
from ..schemas.gm import GMDecision
from ..schemas.persona import Opening
from collections.abc import Awaitable, Callable
from .gm_prompts import GM_SYSTEM_INSTRUCTION, OPENING_SYSTEM_INSTRUCTION, serialize_context

GMTransport = Callable[[str, str], Awaitable[str]]


_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped


@dataclass(frozen=True)
class OpenAICompatibleProvider:
    transport: GMTransport
    timeout_seconds: float

    async def generate_opening(self, chapter_id: str, persona_input: str | None) -> Opening:
        context = json.dumps(
            {
                "chapter_id": chapter_id,
                "background": CHAPTERS[chapter_id].opening,
                "persona_input": persona_input,
            },
            ensure_ascii=False,
        )
        async with asyncio.timeout(self.timeout_seconds):
            response = await self.transport(OPENING_SYSTEM_INSTRUCTION, context)
        return Opening.model_validate_json(_strip_code_fence(response))

    async def make_decision(self, context: GMTurnContext) -> GMDecision:
        context_json = serialize_context(context)
        try:
            async with asyncio.timeout(self.timeout_seconds):
                response_json = await self.transport(GM_SYSTEM_INSTRUCTION, context_json)
            return GMDecision.model_validate_json(_strip_code_fence(response_json))
        except (
            ValidationError,
            TimeoutError,
            ConnectionError,
            httpx.TransportError,
            httpx.HTTPStatusError,
        ) as error:
            raise _translate_http_error(error) from error


def _translate_http_error(error: Exception) -> GMProviderError:
    if isinstance(error, ValidationError):
        return GMProviderError("invalid_output")
    if isinstance(error, httpx.HTTPStatusError):
        if error.response.status_code in _TRANSIENT_STATUS:
            return GMProviderError("transient_provider_error")
        return GMProviderError("provider_error", retryable=False)
    return GMProviderError("transport")


def create_openai_compatible_client(settings: OpenAISettings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.base_url,
        headers={
            "Authorization": f"Bearer {settings.api_key}",
        },
        timeout=settings.timeout_seconds,
    )


def _is_reasoning_model(model: str) -> bool:
    normalized = model.strip().lower()
    return normalized.startswith(("gpt-5", "o1", "o3", "o4"))


def create_openai_compatible_transport(
    client: httpx.AsyncClient,
    model: str,
    *,
    opening: bool = False,
) -> GMTransport:
    schema_model = Opening if opening else GMDecision
    schema_json = json.dumps(schema_model.model_json_schema(), ensure_ascii=False)
    token_options: dict[str, object] = (
        {"max_completion_tokens": 4096, "reasoning_effort": "low"}
        if _is_reasoning_model(model)
        else {"max_tokens": 2048}
    )

    async def generate(system_instruction: str, context_json: str) -> str:
        system_prompt = (
            f"{system_instruction}\n\n"
            f"반드시 아래 JSON Schema에 맞는 순수 JSON 객체만 반환하세요.\n{schema_json}"
        )
        response = await client.post(
            "/chat/completions",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": context_json},
                ],
                "response_format": {"type": "json_object"},
                **token_options,
            },
        )
        response.raise_for_status()
        try:
            payload = response.json()
            choices = payload["choices"]
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ValueError
            choice = choices[0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise GMProviderError("invalid_output") from None
        if message.get("refusal"):
            raise GMProviderError("provider_error", retryable=False)
        if choice.get("finish_reason") not in (None, "stop"):
            return ""
        content = message.get("content")
        return content if isinstance(content, str) else ""

    return generate
