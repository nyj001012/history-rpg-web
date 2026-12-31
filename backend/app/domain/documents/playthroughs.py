from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from .play_logs import PlayLogDocument
from .progress_saves import StageSummaryDocument
from .scene_images import PlaythroughSceneImagesDocument


class PlaythroughDocument(BaseModel):
    playthrough_id: str
    user_id: str
    chapter_id: str
    status: Literal["active", "completed", "abandoned"]
    started_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None
    state: dict[str, Any] = Field(default_factory=dict)
    scene_images: PlaythroughSceneImagesDocument | None = None
    run_order: int | None = Field(default=None, ge=1)
    saved_turn: int | None = Field(default=None, ge=1)
    turn_history: list[PlayLogDocument] | None = None
    stage_summaries: list[StageSummaryDocument] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_finished_at(self) -> Self:
        if self.status == "active" and self.finished_at is not None:
            raise ValueError("Active playthroughs must not have a finished_at value")
        if self.status != "active" and self.finished_at is None:
            raise ValueError("Completed and abandoned playthroughs require finished_at")
        return self
