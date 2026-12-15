import re

from pydantic import Field, field_validator

from ..domain.session.constants import TRUST_DEPLETED, TURN_LIMIT_REACHED
from .common import Choices, GameModel, NonEmptyText, SceneId, Tendency, TrustDelta


_MAX_NPC_REACTION_LENGTH = 80
_MAX_CHOICE_LENGTH = 120


def _squash_repeated_chars(text: str) -> str:
    return re.sub(r"(.)\1{4,}", r"\1\1\1", text)


class GMDecision(GameModel):
    narrative: NonEmptyText
    tendency: Tendency
    trust_delta: TrustDelta
    wealth_delta: int = Field(default=0, ge=-20, le=20)
    influence_delta: int = Field(default=0, ge=-20, le=20)
    scene_id: SceneId
    ending: NonEmptyText | None = None
    choices: Choices = Field(default_factory=list)

    npc_reaction: str | None = None

    @field_validator("npc_reaction")
    @classmethod
    def normalize_reaction(cls, value: str | None) -> str | None:
        normalized = _squash_repeated_chars(" ".join((value or "").split()))
        if not normalized:
            return None
        if len(normalized) <= _MAX_NPC_REACTION_LENGTH:
            return normalized
        first_sentence = re.split(r"(?<=[.!?])\s+", normalized, maxsplit=1)[0]
        if len(first_sentence) <= _MAX_NPC_REACTION_LENGTH:
            return first_sentence
        return f"{first_sentence[: _MAX_NPC_REACTION_LENGTH - 3].rstrip()}..."

    @field_validator("narrative")
    @classmethod
    def validate_narrative(cls, value: str) -> str:
        normalized = _squash_repeated_chars(value)
        if not normalized.strip():
            raise ValueError("지문이 비어 있습니다.")
        # 문장 부호(.!?) 뒤에 공백/줄바꿈 없이 바로 다음 문장이 이어지거나 한 줄에 붙어 있으면 줄바꿈으로 구분합니다.
        normalized = re.sub(r"([.!?]+)(?=[^\s.!?\"'”’)\]])", r"\1\n", normalized)
        normalized = re.sub(r"([.!?]+)[ \t]+(?=[^\s])", r"\1\n", normalized)
        return normalized

    @field_validator("choices")
    @classmethod
    def normalize_choices(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for choice in value:
            text = _squash_repeated_chars(" ".join(choice.split()))
            if not text:
                continue
            if len(text) > _MAX_CHOICE_LENGTH:
                text = f"{text[: _MAX_CHOICE_LENGTH - 3].rstrip()}..."
            cleaned.append(text)
        return cleaned

    @field_validator("ending")
    @classmethod
    def validate_ending(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value or value in {TRUST_DEPLETED, TURN_LIMIT_REACHED}:
            raise ValueError("모델이 지정할 수 없는 엔딩입니다.")
        return value
