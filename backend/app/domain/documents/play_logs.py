from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class PlayLogDocument(BaseModel):
    playthrough_id: str
    chapter_id: str
    turn_number: int = Field(gt=0, strict=True)
    player_input: str
    narrative: str
    tendency: Literal["moderate", "radical", "madness"]
    trust_delta: int = Field(ge=-30, le=25, strict=True)
    scene_id: int = Field(ge=1, le=10, strict=True)
    asset_key: str
    scene_entry_turn: int | None = Field(default=None, ge=1, strict=True)
    choices: list[str] = Field(default_factory=list, max_length=4)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
