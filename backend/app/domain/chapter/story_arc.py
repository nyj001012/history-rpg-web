from bisect import bisect_left
from typing import Literal


NarrativeStage = Literal["setup", "development", "crisis", "climax", "resolution"]
REVOLUTION_CHAPTER_ID = "ch1_revolution"
REVOLUTION_OPENING_DATE = "1789-05-04"
REVOLUTION_OPENING_SEQUENCES = (1, 2)
REVOLUTION_MAX_TURN = 42
REVOLUTION_SOURCE_END_TURNS = (2, 4, 7, 10, 13, 16, 20, 24, 28, 34, 38, 42)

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


def source_position(
    turn: int, max_turn: int, source_count: int, chapter_id: str | None = None,
) -> int:
    if source_count <= 0:
        return 0
    if (chapter_id == REVOLUTION_CHAPTER_ID and max_turn == REVOLUTION_MAX_TURN
            and source_count == len(REVOLUTION_SOURCE_END_TURNS)):
        return min(bisect_left(REVOLUTION_SOURCE_END_TURNS, max(1, turn)), source_count - 1)
    position = round((turn - 1) * (source_count - 1) / max(1, max_turn - 1))
    return max(0, min(position, source_count - 1))
