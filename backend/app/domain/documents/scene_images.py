from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field


SceneImageMediaType = Literal["image/png", "image/jpeg", "image/webp"]
SceneImageFailure = Literal["limit_reached", "generation_failed", "unavailable"]
SceneEntryTurn = Annotated[int, Field(ge=1)]
MAX_SCENE_IMAGE_BYTES = 4 * 1024 * 1024


class ScenePersonaAttributeDocument(BaseModel):
    key: str
    value: str


class SceneAppearanceDocument(BaseModel):
    attributes: list[ScenePersonaAttributeDocument]


class SceneImageInputDocument(BaseModel):
    chapter_id: str
    era: str
    place: str
    scene_id: int = Field(ge=1, le=10)
    narrative: str
    persona: list[ScenePersonaAttributeDocument]
    appearance: SceneAppearanceDocument


class SceneImageKeyDocument(BaseModel):
    session_id: str
    entry_turn: SceneEntryTurn


class SceneImageClaimDocument(BaseModel):
    token: str
    expires_at: datetime
    model: str
    prompt_version: str
    input_hash: str
    reference_image_id: str | None = None


class SceneImageJobDocument(BaseModel):
    key: SceneImageKeyDocument
    input: SceneImageInputDocument
    status: Literal["queued", "claimed", "ready", "fallback"] = "queued"
    claim: SceneImageClaimDocument | None = None
    image_id: str | None = None
    failure: SceneImageFailure | None = None


class PlaythroughSceneImagesDocument(BaseModel):
    appearance: SceneAppearanceDocument
    current_entry_turn: SceneEntryTurn
    first_ready_image_id: str | None = None
    reserved_requests: int = Field(default=0, ge=0)
    next_work_at: datetime | None = None
    jobs: dict[str, SceneImageJobDocument] = Field(default_factory=dict)


class StoredSceneImageDocument(BaseModel):
    id: str
    owner_id: str
    input_hash: str
    content_hash: str
    media_type: SceneImageMediaType
    data: bytes = Field(min_length=1, max_length=MAX_SCENE_IMAGE_BYTES)
