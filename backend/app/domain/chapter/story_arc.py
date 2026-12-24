from typing import Literal


NarrativeStage = Literal["setup", "development", "crisis", "climax", "resolution"]
REVOLUTION_CHAPTER_ID = "ch1_revolution"
REVOLUTION_OPENING_DATE = "1789-05-04"
REVOLUTION_OPENING_SEQUENCES = (1, 2)

_REVOLUTION_STAGES: tuple[NarrativeStage, ...] = (
    "setup", "setup",
    "development", "development", "development", "development",
    "crisis", "crisis", "crisis",
    "climax",
    "resolution", "resolution",
)


def stage_for_source(chapter_id: str, sequence: int) -> NarrativeStage | None:
    if chapter_id == REVOLUTION_CHAPTER_ID and 1 <= sequence <= len(_REVOLUTION_STAGES):
        return _REVOLUTION_STAGES[sequence - 1]
    return None


def source_position(turn: int, max_turn: int, source_count: int) -> int:
    return round((turn - 1) * (source_count - 1) / max(1, max_turn - 1))
