import re
from dataclasses import dataclass, field
from math import isfinite
from os import getenv
from pathlib import Path
from typing import Literal


DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_TIMEOUT_SECONDS = 20.0
DEFAULT_GEMINI_THINKING_BUDGET = 0
DEFAULT_LLM_PROVIDER: Literal["gemini", "openai_compatible"] = "gemini"
DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_LLM_TIMEOUT_SECONDS = 20.0
DEFAULT_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def _load_env_file(path: Path) -> dict[str, str]:
    try:
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}

    values: dict[str, str] = {}
    for line in contents.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key:
            continue

        quoted = re.fullmatch(r"""(['"])(.*?)\1(?:\s*#.*)?""", value.strip())
        if quoted:
            value = quoted[2]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key] = value
    return values


def _parse_positive_timeout(raw: str, env_name: str, default: float) -> float:
    text = raw.strip()
    try:
        value = float(text or default)
        if not (isfinite(value) and value > 0):
            raise ValueError
    except ValueError:
        raise ValueError(f"{env_name} must be a positive finite number") from None
    return value


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str = field(repr=False)
    model: str
    timeout_seconds: float = DEFAULT_GEMINI_TIMEOUT_SECONDS
    thinking_budget: int | None = DEFAULT_GEMINI_THINKING_BUDGET

    @classmethod
    def from_environment(cls) -> "GeminiSettings":
        file_values = _load_env_file(DEFAULT_ENV_PATH)
        timeout_seconds = _parse_positive_timeout(
            getenv("GEMINI_TIMEOUT_SECONDS", file_values.get("GEMINI_TIMEOUT_SECONDS", "")),
            "GEMINI_TIMEOUT_SECONDS",
            DEFAULT_GEMINI_TIMEOUT_SECONDS,
        )

        raw_budget = getenv(
            "GEMINI_THINKING_BUDGET", file_values.get("GEMINI_THINKING_BUDGET", "")
        ).strip()
        if not raw_budget:
            thinking_budget = DEFAULT_GEMINI_THINKING_BUDGET
        else:
            try:
                thinking_budget = int(raw_budget)
            except ValueError:
                raise ValueError(
                    "GEMINI_THINKING_BUDGET must be a non-negative integer"
                ) from None
            if thinking_budget < 0:
                raise ValueError(
                    "GEMINI_THINKING_BUDGET must be a non-negative integer"
                )

        return cls(
            api_key=getenv("GEMINI_API_KEY", file_values.get("GEMINI_API_KEY", "")).strip(),
            model=getenv("GEMINI_MODEL", file_values.get("GEMINI_MODEL", "")).strip()
            or DEFAULT_GEMINI_MODEL,
            timeout_seconds=timeout_seconds,
            thinking_budget=thinking_budget,
        )


@dataclass(frozen=True)
class LLMSettings:
    provider: Literal["gemini", "openai_compatible"] = DEFAULT_LLM_PROVIDER
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    model: str = DEFAULT_LLM_MODEL
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS

    @classmethod
    def from_environment(cls) -> "LLMSettings":
        file_values = _load_env_file(DEFAULT_ENV_PATH)
        raw_provider = (
            getenv("LLM_PROVIDER", file_values.get("LLM_PROVIDER", "")).strip().lower()
            or DEFAULT_LLM_PROVIDER
        )
        if raw_provider not in ("gemini", "openai_compatible"):
            raise ValueError("LLM_PROVIDER must be 'gemini' or 'openai_compatible'")

        timeout_seconds = _parse_positive_timeout(
            getenv("LLM_TIMEOUT_SECONDS", file_values.get("LLM_TIMEOUT_SECONDS", "")),
            "LLM_TIMEOUT_SECONDS",
            DEFAULT_LLM_TIMEOUT_SECONDS,
        )
        base_url = getenv("LLM_BASE_URL", file_values.get("LLM_BASE_URL", "")).strip().rstrip("/")
        api_key = getenv("LLM_API_KEY", file_values.get("LLM_API_KEY", "")).strip()
        if raw_provider == "openai_compatible" and api_key and not base_url:
            raise ValueError("LLM_BASE_URL is required when LLM_PROVIDER=openai_compatible")

        return cls(
            provider=raw_provider,  # type: ignore[arg-type]
            base_url=base_url,
            api_key=api_key,
            model=getenv("LLM_MODEL", file_values.get("LLM_MODEL", "")).strip()
            or DEFAULT_LLM_MODEL,
            timeout_seconds=timeout_seconds,
        )


@dataclass(frozen=True)
class MongoSettings:
    uri: str = field(default="", repr=False)
    db_name: str = "history_rpg"
    timeout_ms: int = 5000

    @classmethod
    def from_environment(cls) -> "MongoSettings":
        file_values = _load_env_file(DEFAULT_ENV_PATH)
        return cls(
            uri=getenv("DB_URI", file_values.get("DB_URI", "")).strip(),
            db_name=getenv("DB_NAME", file_values.get("DB_NAME", "")).strip() or cls.db_name,
        )


@dataclass(frozen=True)
class SceneImageSettings:
    model: str = "gemini-3.1-flash-image"
    timeout_seconds: float = 60.0
    request_limit: int = 3

    @classmethod
    def from_environment(cls) -> "SceneImageSettings":
        values = _load_env_file(DEFAULT_ENV_PATH)
        model = getenv("SCENE_IMAGE_MODEL", values.get("SCENE_IMAGE_MODEL", "")).strip()
        timeout = _parse_positive_timeout(
            getenv("SCENE_IMAGE_TIMEOUT_SECONDS", values.get("SCENE_IMAGE_TIMEOUT_SECONDS", "")),
            "SCENE_IMAGE_TIMEOUT_SECONDS",
            60.0,
        )
        raw_limit = getenv("SCENE_IMAGE_REQUEST_LIMIT", values.get("SCENE_IMAGE_REQUEST_LIMIT", "")).strip()
        try:
            limit = int(raw_limit or "3")
            if limit < 0:
                raise ValueError
        except ValueError:
            raise ValueError("SCENE_IMAGE_REQUEST_LIMIT must be a non-negative integer") from None
        return cls(model=model or cls.model, timeout_seconds=timeout, request_limit=limit)
