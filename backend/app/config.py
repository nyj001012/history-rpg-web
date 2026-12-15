import re
from dataclasses import dataclass, field
from math import isfinite
from os import getenv
from pathlib import Path


DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_GEMINI_TIMEOUT_SECONDS = 20.0
DEFAULT_GEMINI_THINKING_BUDGET = 0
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


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str = field(repr=False)
    model: str
    timeout_seconds: float = DEFAULT_GEMINI_TIMEOUT_SECONDS
    thinking_budget: int | None = DEFAULT_GEMINI_THINKING_BUDGET

    @classmethod
    def from_environment(cls) -> "GeminiSettings":
        file_values = _load_env_file(DEFAULT_ENV_PATH)
        timeout = getenv(
            "GEMINI_TIMEOUT_SECONDS", file_values.get("GEMINI_TIMEOUT_SECONDS", "")
        ).strip()
        try:
            timeout_seconds = float(timeout or DEFAULT_GEMINI_TIMEOUT_SECONDS)
            if not (isfinite(timeout_seconds) and timeout_seconds > 0):
                raise ValueError
        except ValueError:
            raise ValueError(
                "GEMINI_TIMEOUT_SECONDS must be a positive finite number"
            ) from None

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
