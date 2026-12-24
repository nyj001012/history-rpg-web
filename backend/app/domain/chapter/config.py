from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ChapterConfig:
    chapter_id: str
    opening: str
    choices: tuple[str, ...]
    initial_trust: Literal[50] = 50
    initial_scene: int = 1
    max_trust: int = 100
    max_turn: int = 20
    image_era: str = ""
    image_place: str = ""
    image_rules: tuple[str, ...] = ()
    image_style_id: str = ""
    opening_date: str | None = None
