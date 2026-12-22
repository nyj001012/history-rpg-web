from pydantic import BaseModel

from .common import Choices, NonEmptyText, SceneId
from .persona import Persona, PlayerStats, Score
from .status_report import PlayerStatusReport


class HistoryEntry(BaseModel):
    turn: int
    scene_id: SceneId
    narrative: NonEmptyText
    choices: Choices
    player_input: str | None
    scene_entry_turn: int
    image_id: str | None


class SessionSnapshot(BaseModel):
    chapter_id: str
    session_id: str
    turn: int
    scene_id: SceneId
    persona: Persona
    stats: PlayerStats
    report: PlayerStatusReport | None
    current_trust: Score
    is_ended: bool
    ending: NonEmptyText | None
    history: list[HistoryEntry]
