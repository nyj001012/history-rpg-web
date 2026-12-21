from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from .common import Choices, GameModel, NonEmptyText, SceneId, Tendency, TrustDelta
from .game_save import TurnSaveOutcome
from .persona import Persona, PlayerStats, Score
from .scene_images import SceneEntryTurn, SceneImageStatus


class PlayerStatusReport(GameModel):
    model_config = ConfigDict(frozen=True)

    persona: Persona
    stats: PlayerStats
    latest_tendency: Tendency | None
    madness_score: Score | None
    player_type: Literal["온건형", "급진형", "광기형"] | None
    npc_reaction: str | None


class PlayerResponse(GameModel):
    persona: Persona
    stats: PlayerStats
    current_trust: Score

    @model_validator(mode="after")
    def check_trust(self) -> Self:
        if self.current_trust != self.stats.trust:
            raise ValueError("현재 신뢰도가 스탯과 다릅니다.")
        return self


class RecordedStart(PlayerResponse):
    session_id: NonEmptyText
    chapter_id: NonEmptyText
    turn: Literal[1]
    narrative: NonEmptyText
    scene_id: SceneId
    asset_key: str
    choices: Choices


class StartResponse(RecordedStart):
    report: PlayerStatusReport
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None


class RecordedTurn(PlayerResponse):
    model_config = ConfigDict(frozen=True)

    session_id: NonEmptyText
    chapter_id: NonEmptyText
    turn: int = Field(ge=2, le=20)
    narrative: NonEmptyText
    tendency: Tendency
    trust_delta: TrustDelta
    scene_id: SceneId
    asset_key: str
    ending: NonEmptyText | None
    choices: Choices


class GameTurn(RecordedTurn):
    report: PlayerStatusReport
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None
    ending_scene_entry_turn: SceneEntryTurn | None = None


class TurnResponse(GameTurn):
    save: TurnSaveOutcome


class Error(GameModel):
    detail: str
