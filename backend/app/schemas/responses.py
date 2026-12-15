from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from .common import Choices, GameModel, NonEmptyText, SceneId, Tendency, TrustDelta
from .persona import Persona, PlayerStats, Score


class PlayerResponse(GameModel):
    persona: Persona
    stats: PlayerStats
    current_trust: Score

    @model_validator(mode="after")
    def check_trust(self) -> Self:
        if self.current_trust != self.stats.trust:
            raise ValueError("현재 신뢰도가 스탯과 다릅니다.")
        return self


class StartResponse(PlayerResponse):
    session_id: NonEmptyText
    chapter_id: NonEmptyText
    turn: Literal[1]
    narrative: NonEmptyText
    scene_id: SceneId
    asset_key: str
    choices: Choices


class TurnResponse(GameModel):
    model_config = ConfigDict(frozen=True)

    session_id: NonEmptyText
    chapter_id: NonEmptyText
    turn: int = Field(ge=2, le=20)
    narrative: NonEmptyText
    tendency: Tendency
    trust_delta: TrustDelta
    current_trust: int = Field(ge=0, le=100)
    scene_id: SceneId
    asset_key: str
    ending: NonEmptyText | None
    choices: Choices


class Error(GameModel):
    detail: str
