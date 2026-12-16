import os
from pathlib import Path

import pytest

from app import config
from app.config import MongoSettings


@pytest.fixture
def env_file(monkeypatch, tmp_path):
    path = tmp_path / ".env"
    monkeypatch.setattr(config, "DEFAULT_ENV_PATH", path)
    for key in (
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_TIMEOUT_SECONDS",
        "OPENAI_BASE_URL",
        "OPENAI_IMAGE_MODEL",
        "SCENE_IMAGE_TIMEOUT_SECONDS",
        "SCENE_IMAGE_REQUEST_LIMIT",
        "LLM_PROVIDER",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_TIMEOUT_SECONDS",
        "DB_URI",
        "DB_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    return path


def test_default_env_path_is_in_backend():
    assert config.DEFAULT_ENV_PATH == Path(config.__file__).resolve().parents[1] / ".env"


def test_settings_read_dotenv_without_mutating_os_environment(env_file, monkeypatch, tmp_path):
    env_file.write_text(
        "  # OPENAI_MODEL=ignored\n"
        "\n"
        'OPENAI_API_KEY = "file-key#part=value" # quoted value\n'
        "OPENAI_MODEL='file-model'\n"
        "OPENAI_TIMEOUT_SECONDS=3.5\n"
        'DB_URI="mongodb://localhost:27017/?authSource=admin"\n'
        "DB_NAME=file_db # unquoted value\n",
        encoding="utf-8",
    )
    other_directory = tmp_path / "other"
    other_directory.mkdir()
    monkeypatch.chdir(other_directory)
    environment_before = dict(os.environ)

    openai = config.OpenAISettings.from_environment()
    mongo = MongoSettings.from_environment()

    assert openai.api_key == "file-key#part=value"
    assert openai.model == "file-model"
    assert openai.timeout_seconds == 3.5
    assert mongo.uri == "mongodb://localhost:27017/?authSource=admin"
    assert mongo.db_name == "file_db"
    assert openai.api_key not in repr(openai)
    assert mongo.uri not in repr(mongo)
    assert dict(os.environ) == environment_before


def test_os_environment_takes_precedence_over_dotenv(env_file, monkeypatch):
    env_file.write_text(
        "OPENAI_API_KEY=file-key\n"
        "OPENAI_MODEL=file-model\n"
        "OPENAI_TIMEOUT_SECONDS=1.5\n"
        "DB_URI=mongodb://localhost:27017\n"
        "DB_NAME=file_db\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "os-key")
    monkeypatch.setenv("OPENAI_MODEL", "os-model")
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "4.5")
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setenv("DB_NAME", "os_db")

    openai = config.OpenAISettings.from_environment()
    mongo = MongoSettings.from_environment()

    assert openai.api_key == "os-key"
    assert openai.model == "os-model"
    assert openai.timeout_seconds == 4.5
    assert mongo.uri == ""
    assert mongo.db_name == "os_db"


def test_be02_defaults_and_legacy_settings_ignored(env_file, monkeypatch):
    env_file.write_text(
        "LLM_API_KEY=old-key\nLLM_MODEL=old-model\nLLM_PROVIDER=gemini\n"
        "SCENE_IMAGE_MODEL=old-image\nOPENAI_BASE_URL=\nOPENAI_MODEL=\n"
        "OPENAI_TIMEOUT_SECONDS= # default\nOPENAI_IMAGE_MODEL=\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GEMINI_API_KEY", "ignored")
    settings = config.OpenAISettings.from_environment()
    images = config.SceneImageSettings.from_environment()
    assert (settings.api_key, settings.base_url, settings.model, settings.timeout_seconds) == (
        "", "https://api.openai.com/v1", "gpt-5.4-mini", 20,
    )
    assert (images.model, images.timeout_seconds, images.request_limit) == (
        "gpt-image-2.6-flare", 60, 3,
    )


def test_be02_explicit_empty_key_overrides_file(env_file, monkeypatch):
    env_file.write_text("OPENAI_API_KEY=file-key\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    assert config.OpenAISettings.from_environment().api_key == ""


@pytest.mark.parametrize(
    ("setting", "env_key"),
    [("OpenAISettings", "OPENAI_TIMEOUT_SECONDS"), ("SceneImageSettings", "SCENE_IMAGE_TIMEOUT_SECONDS")],
)
@pytest.mark.parametrize("bad", ["0", "-1", "inf", "nan"])
def test_be02_requires_positive_finite_timeout(env_file, monkeypatch, setting, env_key, bad):
    monkeypatch.setenv(env_key, bad)
    with pytest.raises(ValueError, match=env_key):
        getattr(config, setting).from_environment()


@pytest.mark.parametrize("bad", ["-1", "0.5"])
def test_be02_requires_nonnegative_integer_limit(env_file, monkeypatch, bad):
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", bad)
    with pytest.raises(ValueError, match="SCENE_IMAGE_REQUEST_LIMIT"):
        config.SceneImageSettings.from_environment()


def test_be02_accepts_zero_limit(env_file, monkeypatch):
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "0")
    assert config.SceneImageSettings.from_environment().request_limit == 0
