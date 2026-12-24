import logging
from dataclasses import dataclass
from typing import Protocol

from pydantic import ValidationError

from ..domain.chapter.config import ChapterConfig
from ..domain.documents import HistoricalSourceDocument
from ..domain.session.game_session import default_opening
from ..schemas.persona import Opening, PersonaAttribute


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class OpeningContext:
    chapter: ChapterConfig
    persona_input: str | None
    historical_sources: tuple[HistoricalSourceDocument, ...]


class OpeningProvider(Protocol):
    async def generate_opening(self, context: OpeningContext) -> Opening: ...


async def get_opening(
    chapter: ChapterConfig, persona_input: str | None, provider: OpeningProvider | None,
    historical_sources: tuple[HistoricalSourceDocument, ...] = (),
) -> Opening:
    text = (persona_input or "").strip() or None
    if provider is None:
        reason = "missing_key"
    else:
        try:
            return await provider.generate_opening(OpeningContext(chapter, text, historical_sources))
        except ValidationError:
            reason = "invalid_output"
        except TimeoutError:
            reason = "timeout"
        except Exception:
            reason = "provider_error"

    _LOGGER.warning("기본 오프닝 사용 (%s)", reason)
    opening = default_opening(chapter)
    if text is None:
        return opening
    # Keep the player's description without inventing a profession on provider failure.
    return opening.model_copy(update={"persona": [PersonaAttribute(key="설정", value=text)]})
