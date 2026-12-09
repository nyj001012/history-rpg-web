from typing import Any

from pydantic import BaseModel, Field


class ChapterPartDocument(BaseModel):
    sequence: int = Field(gt=0, strict=True)
    title: str
    summary: str


class ChapterDocument(BaseModel):
    chapter_id: str
    title: str
    summary: str
    historical_year: int
    parts: list[ChapterPartDocument] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
