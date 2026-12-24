import re
from dataclasses import dataclass, field
from math import isfinite
from os import getenv
from pathlib import Path


DEFAULT_LLM_MODEL = "gpt-5.4-mini"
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
class OpenAISettings:
    base_url: str = "https://api.openai.com/v1"
    api_key: str = field(default="", repr=False)
    model: str = DEFAULT_LLM_MODEL
    timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS

    @classmethod
    def from_environment(cls) -> "OpenAISettings":
        file_values = _load_env_file(DEFAULT_ENV_PATH)
        timeout_seconds = _parse_positive_timeout(
            getenv("OPENAI_TIMEOUT_SECONDS", file_values.get("OPENAI_TIMEOUT_SECONDS", "")),
            "OPENAI_TIMEOUT_SECONDS",
            DEFAULT_LLM_TIMEOUT_SECONDS,
        )
        base_url = getenv("OPENAI_BASE_URL", file_values.get("OPENAI_BASE_URL", "")).strip().rstrip("/") or cls.base_url
        api_key = getenv("OPENAI_API_KEY", file_values.get("OPENAI_API_KEY", "")).strip()

        return cls(
            base_url=base_url,
            api_key=api_key,
            model=getenv("OPENAI_MODEL", file_values.get("OPENAI_MODEL", "")).strip()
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
    model: str = "gpt-image-2.6-flare"
    timeout_seconds: float = 60.0
    request_limit: int = 6

    @classmethod
    def from_environment(cls) -> "SceneImageSettings":
        values = _load_env_file(DEFAULT_ENV_PATH)
        model = getenv("OPENAI_IMAGE_MODEL", values.get("OPENAI_IMAGE_MODEL", "")).strip()
        timeout = _parse_positive_timeout(
            getenv("SCENE_IMAGE_TIMEOUT_SECONDS", values.get("SCENE_IMAGE_TIMEOUT_SECONDS", "")),
            "SCENE_IMAGE_TIMEOUT_SECONDS",
            60.0,
        )
        raw_limit = getenv("SCENE_IMAGE_REQUEST_LIMIT", values.get("SCENE_IMAGE_REQUEST_LIMIT", "")).strip()
        try:
            limit = int(raw_limit) if raw_limit else cls.request_limit
            if limit < 0:
                raise ValueError
        except ValueError:
            raise ValueError("SCENE_IMAGE_REQUEST_LIMIT must be a non-negative integer") from None
        return cls(model=model or cls.model, timeout_seconds=timeout, request_limit=limit)
