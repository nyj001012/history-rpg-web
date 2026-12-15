from pydantic import Field, field_validator

from ..domain.session.constants import TRUST_DEPLETED, TURN_LIMIT_REACHED
from .common import Choices, GameModel, NonEmptyText, SceneId, Tendency, TrustDelta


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
        return (value or "").strip() or None

    @field_validator("narrative")
    @classmethod
    def validate_narrative(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("지문이 비어 있습니다.")
        return value

    @field_validator("ending")
    @classmethod
    def validate_ending(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value or value in {TRUST_DEPLETED, TURN_LIMIT_REACHED}:
            raise ValueError("모델이 지정할 수 없는 엔딩입니다.")
        return value
