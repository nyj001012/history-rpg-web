import logging
from typing import Protocol

from pydantic import ValidationError

from ..domain.chapter.config import ChapterConfig
from ..domain.session.game_session import default_opening
from ..schemas.persona import Opening


_LOGGER = logging.getLogger(__name__)


class OpeningProvider(Protocol):
    async def generate_opening(self, chapter_id: str, persona_input: str | None) -> Opening: ...


async def get_opening(
    chapter: ChapterConfig, persona_input: str | None, provider: OpeningProvider | None
) -> Opening:
    if provider is None:
        reason = "missing_key"
    else:
        try:
            text = (persona_input or "").strip() or None
            return await provider.generate_opening(chapter.chapter_id, text)
        except ValidationError:
            reason = "invalid_output"
        except TimeoutError:
            reason = "timeout"
        except Exception:
            reason = "provider_error"

    _LOGGER.warning("기본 오프닝 사용 (%s)", reason)
    return default_opening(chapter)
