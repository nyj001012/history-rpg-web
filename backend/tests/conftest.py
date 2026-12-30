import os
from base64 import b64decode
from dataclasses import replace

import pytest

from app import config


@pytest.fixture(autouse=True)
def isolate_local_settings(monkeypatch):
    local_env_path = config.DEFAULT_ENV_PATH
    load_env_file = config._load_env_file

    def load_test_env_file(path):
        if path == local_env_path:
            return {}
        return load_env_file(path)

    monkeypatch.setattr(config, "_load_env_file", load_test_env_file)
    if os.getenv("DB_TEST_URI") == "":
        monkeypatch.delenv("DB_TEST_URI")

    # 테스트에서 지정한 키만 외부 서비스 설정에 반영한다.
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


@pytest.fixture
def seed_image_stages(monkeypatch):
    from app.domain.chapter.constants import CHAPTERS
    from app.infrastructure.seed_historical_sources import DEFAULT_SEEDS_DIR, load_historical_source_seeds

    def seed(database, entries):
        chapter_id = "ch1_revolution"
        chapter = CHAPTERS[chapter_id]
        if chapter.max_turn == 42:
            # Synthetic per-turn sources exercise image adapters independently of chapter pacing.
            chapter = replace(chapter, max_turn=20)
            monkeypatch.setitem(CHAPTERS, chapter_id, chapter)
        template = load_historical_source_seeds(DEFAULT_SEEDS_DIR / f"{chapter_id}.json")[0]
        stage = "setup"
        rows = []
        for sequence in range(1, chapter.max_turn + 1):
            # One source per input turn makes each fixture boundary deterministic.
            stage = entries.get(sequence + 1, stage)
            row = template.model_dump()
            row.update(source_id=f"fixture_{sequence}", sequence=sequence, stage=stage)
            rows.append(row)
        database.historical_sources.insert_many(rows)
    return seed
