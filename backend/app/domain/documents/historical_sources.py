from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


from ..chapter.story_arc import NarrativeStage


class SourceCitation(BaseModel):
    source_name: str = Field(min_length=1)
    author: str | None = None
    published_year: str | None = None
    url: str | None = None
    note: str | None = None

    @field_validator("source_name")
    @classmethod
    def validate_source_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Source name must not be blank")
        return value


class HistoricalSourceDocument(BaseModel):
    source_id: str = Field(min_length=1)
    chapter_id: str = Field(min_length=1)
    sequence: int = Field(gt=0, strict=True)
    stage: NarrativeStage | None = None
    event_date_label: str = Field(min_length=1)
    event_sort_key: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    excerpt: str | None = None
    source_type: Literal["primary", "secondary", "chronicle"] = "secondary"
    key_figures: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    citations: list[SourceCitation] = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
