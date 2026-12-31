from datetime import datetime

from pydantic import BaseModel, Field

from ...schemas.common import Choices, NonEmptyText, SceneId
from ...schemas.persona import Persona, PlayerStats, Score
from ..chapter.story_arc import NarrativeStage
from ..session.status_report import PlayerStatusReport


class HistoryEntryDocument(BaseModel):
    turn: int = Field(ge=1)
    scene_id: SceneId
    narrative: NonEmptyText
    choices: Choices
    player_input: str | None = None
    scene_entry_turn: int = Field(ge=1)
    image_id: str | None = None


class StageSummaryDocument(BaseModel):
    stage: NarrativeStage
    from_turn: int
    to_turn: int
    summary: str


class ProgressSnapshotDocument(BaseModel):
    chapter_id: str
    session_id: str
    turn: int = Field(ge=1)
    scene_id: SceneId
    persona: Persona
    stats: PlayerStats
    report: PlayerStatusReport | None
    current_trust: Score
    is_ended: bool
    ending: NonEmptyText | None
    history: list[HistoryEntryDocument]
    stage_summaries: list[StageSummaryDocument] = Field(default_factory=list)


class ProgressSaveDocument(BaseModel):
    user_id: str
    chapter_id: str
    playthrough_id: str
    run_order: int = Field(ge=1)
    turn: int = Field(ge=1)
    saved_at: datetime | None = None
    snapshot: ProgressSnapshotDocument
