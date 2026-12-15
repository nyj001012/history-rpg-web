import os
from pathlib import Path

import pytest

from app import config
from app.config import GeminiSettings, MongoSettings


@pytest.fixture
def env_file(monkeypatch, tmp_path):
    path = tmp_path / ".env"
    monkeypatch.setattr(config, "DEFAULT_ENV_PATH", path)
    for key in (
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_TIMEOUT_SECONDS",
        "GEMINI_THINKING_BUDGET",
        "DB_URI",
        "DB_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    return path


def test_default_env_path_is_in_backend():
    assert config.DEFAULT_ENV_PATH == Path(config.__file__).resolve().parents[1] / ".env"


def test_gemini_defaults_without_env_file(env_file):
    settings = GeminiSettings.from_environment()

    assert settings.api_key == ""
    assert settings.model == "gemini-4-hydrogen"
    assert settings.timeout_seconds == 20.0
    assert settings.thinking_budget == 0


def test_gemini_timeout_defaults_with_a_dotenv_comment_and_no_value(env_file):
    env_file.write_text("GEMINI_TIMEOUT_SECONDS= # use default\n", encoding="utf-8")

    assert GeminiSettings.from_environment().timeout_seconds == 20.0


@pytest.mark.parametrize(("value", "expected"), [(" 2.5 ", 2.5), ("   ", 20.0)])
def test_gemini_timeout(env_file, monkeypatch, value, expected):
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", value)

    assert GeminiSettings.from_environment().timeout_seconds == expected


@pytest.mark.parametrize("value", ["0", "-5", "abc", "nan", "inf", "-inf"])
def test_gemini_rejects_invalid_timeout(env_file, monkeypatch, value):
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", value)

    with pytest.raises(ValueError, match="GEMINI_TIMEOUT_SECONDS"):
        GeminiSettings.from_environment()


@pytest.mark.parametrize(("value", "expected"), [("0", 0), (" 512 ", 512), ("   ", 0)])
def test_gemini_thinking_budget(env_file, monkeypatch, value, expected):
    monkeypatch.setenv("GEMINI_THINKING_BUDGET", value)

    assert GeminiSettings.from_environment().thinking_budget == expected


@pytest.mark.parametrize("value", ["-1", "1.5", "abc", "true"])
def test_gemini_rejects_invalid_thinking_budget(env_file, monkeypatch, value):
    monkeypatch.setenv("GEMINI_THINKING_BUDGET", value)

    with pytest.raises(ValueError, match="GEMINI_THINKING_BUDGET"):
        GeminiSettings.from_environment()


def test_settings_read_dotenv_without_mutating_os_environment(env_file, monkeypatch, tmp_path):
    env_file.write_text(
        "  # GEMINI_MODEL=ignored\n"
        "\n"
        'GEMINI_API_KEY = "file-key#part=value" # quoted value\n'
        "GEMINI_MODEL='file-model'\n"
        "GEMINI_TIMEOUT_SECONDS=3.5\n"
        'DB_URI="mongodb://localhost:27017/?authSource=admin"\n'
        "DB_NAME=file_db # unquoted value\n",
        encoding="utf-8",
    )
    other_directory = tmp_path / "other"
    other_directory.mkdir()
    monkeypatch.chdir(other_directory)
    environment_before = dict(os.environ)

    gemini = GeminiSettings.from_environment()
    mongo = MongoSettings.from_environment()

    assert gemini.api_key == "file-key#part=value"
    assert gemini.model == "file-model"
    assert gemini.timeout_seconds == 3.5
    assert mongo.uri == "mongodb://localhost:27017/?authSource=admin"
    assert mongo.db_name == "file_db"
    assert gemini.api_key not in repr(gemini)
    assert mongo.uri not in repr(mongo)
    assert dict(os.environ) == environment_before


def test_os_environment_takes_precedence_over_dotenv(env_file, monkeypatch):
    env_file.write_text(
        "GEMINI_API_KEY=file-key\n"
        "GEMINI_MODEL=file-model\n"
        "GEMINI_TIMEOUT_SECONDS=1.5\n"
        "DB_URI=mongodb://localhost:27017\n"
        "DB_NAME=file_db\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GEMINI_API_KEY", "os-key")
    monkeypatch.setenv("GEMINI_MODEL", "os-model")
    monkeypatch.setenv("GEMINI_TIMEOUT_SECONDS", "4.5")
    monkeypatch.setenv("DB_URI", "")
    monkeypatch.setenv("DB_NAME", "os_db")

    gemini = GeminiSettings.from_environment()
    mongo = MongoSettings.from_environment()

    assert gemini.api_key == "os-key"
    assert gemini.model == "os-model"
    assert gemini.timeout_seconds == 4.5
    assert mongo.uri == ""
    assert mongo.db_name == "os_db"
