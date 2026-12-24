from pydantic import Field

from .common import GameModel
from .game_save import TurnSaveOutcome
from ..domain.session.scene_record import PlayerResponse as PlayerResponse, RecordedStart as RecordedStart, RecordedTurn as RecordedTurn
from ..domain.session.status_report import PlayerStatusReport
from .scene_images import SceneEntryTurn, SceneImageStatus


class StartResponse(RecordedStart):
    report: PlayerStatusReport
    max_turn: int = Field(gt=0)
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None


class GameTurn(RecordedTurn):
    report: PlayerStatusReport
    max_turn: int | None = Field(default=None, gt=0)
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None
    ending_scene_entry_turn: SceneEntryTurn | None = None


class TurnResponse(GameTurn):
    max_turn: int = Field(gt=0)
    save: TurnSaveOutcome


class Error(GameModel):
    detail: str
