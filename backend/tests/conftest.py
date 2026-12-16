from base64 import b64decode

import pytest


@pytest.fixture(autouse=True)
def isolate_provider(monkeypatch):
    # 빈 환경 변수로 로컬 .env의 실제 키보다 우선하도록 한다.
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "")


@pytest.fixture
def asset_registry():
    from app.domain.session.scene_assets import REGISTERED_ASSET_KEYS

    previous = REGISTERED_ASSET_KEYS.copy()
    REGISTERED_ASSET_KEYS.clear()
    try:
        yield REGISTERED_ASSET_KEYS
    finally:
        REGISTERED_ASSET_KEYS.clear()
        REGISTERED_ASSET_KEYS.update(previous)


@pytest.fixture
def publish_assets(asset_registry, tmp_path):
    from app.domain.session.scene_assets import record_asset_generation_result

    pixel = b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
    )

    def publish(*keys):
        for key in keys:
            png = tmp_path / f"{key}.png"
            png.write_bytes(pixel)
            record_asset_generation_result(key, png)

    return publish
