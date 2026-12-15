import asyncio
from types import SimpleNamespace

import pytest
from google.genai import types

from app.infrastructure.gemini import create_gemini_transport


class _FakeModels:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text="{}")


def _make_fake_client():
    models = _FakeModels()
    client = SimpleNamespace(aio=SimpleNamespace(models=models))
    return client, models


@pytest.mark.parametrize("budget", [0, 256])
def test_create_gemini_transport_passes_thinking_config(budget):
    client, models = _make_fake_client()
    transport = create_gemini_transport(client, "gemini-4-hydrogen", thinking_budget=budget)

    result = asyncio.run(transport("system", "{}"))

    assert result == "{}"
    assert len(models.calls) == 1
    config = models.calls[0]["config"]
    assert isinstance(config, types.GenerateContentConfig)
    assert config.thinking_config == types.ThinkingConfig(thinking_budget=budget)


def test_create_gemini_transport_omits_thinking_config_when_none():
    client, models = _make_fake_client()
    transport = create_gemini_transport(client, "gemini-4-hydrogen")

    asyncio.run(transport("system", "{}"))

    config = models.calls[0]["config"]
    assert config.thinking_config is None
