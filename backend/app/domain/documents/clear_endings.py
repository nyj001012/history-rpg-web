from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from .scene_images import SceneEntryTurn
from .progress_saves import ProgressSnapshotDocument


class ClearEndingDocument(BaseModel):
    playthrough_id: str
    chapter_id: str
    ending_code: str
    ending_title: str
    final_stats: dict[str, Any] = Field(default_factory=dict)
    real_history_diff: str
    cleared_at: datetime
    user_id: str | None = None
    ending_scene_entry_turn: SceneEntryTurn | None = None
    snapshot: ProgressSnapshotDocument | None = None
