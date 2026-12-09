from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ClearEndingDocument(BaseModel):
    playthrough_id: str
    chapter_id: str
    ending_code: str
    ending_title: str
    final_stats: dict[str, Any] = Field(default_factory=dict)
    real_history_diff: str
    cleared_at: datetime
