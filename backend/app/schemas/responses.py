from typing import Annotated

from pydantic import Field, StringConstraints

from .common import GameModel
from .game_save import TurnSaveOutcome
from ..domain.session.scene_record import PlayerResponse as PlayerResponse, RecordedStart as RecordedStart, RecordedTurn as RecordedTurn
from ..domain.session.status_report import PlayerStatusReport
from .scene_images import SceneEntryTurn, SceneImageStatus


class SourceProgress(GameModel):
    sequence: int = Field(gt=0)
    total: int = Field(gt=0)
    title: str = Field(min_length=1)


class StartResponse(RecordedStart):
    report: PlayerStatusReport
    max_turn: int = Field(gt=0)
    source_progress: SourceProgress | None = None
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None


class GameTurn(RecordedTurn):
    report: PlayerStatusReport
    max_turn: int | None = Field(default=None, gt=0)
    source_progress: SourceProgress | None = None
    scene_entry_turn: SceneEntryTurn | None = None
    scene_image: SceneImageStatus | None = None
    ending_scene_entry_turn: SceneEntryTurn | None = None


class EndingDetail(GameModel):
    ending_title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    epilogue: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1800)]
    real_history_diff: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class TurnResponse(GameTurn):
    max_turn: int = Field(gt=0)
    save: TurnSaveOutcome
    ending_detail: EndingDetail | None = None


class Error(GameModel):
    detail: str
