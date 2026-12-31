from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field

from ..domain.documents.scene_images import SceneEntryTurn, SceneImageFailure, SceneImageJobDocument
from .common import GameModel


class SceneImagePending(GameModel):
    entry_turn: SceneEntryTurn
    status: Literal["pending"] = "pending"


class SceneImageReady(GameModel):
    entry_turn: SceneEntryTurn
    status: Literal["ready"] = "ready"
    image_url: str


class SceneImageFallback(GameModel):
    entry_turn: SceneEntryTurn
    status: Literal["fallback"] = "fallback"
    reason: SceneImageFailure


SceneImageStatus = Annotated[
    SceneImagePending | SceneImageReady | SceneImageFallback, Field(discriminator="status")
]


def scene_image_status(job: SceneImageJobDocument) -> SceneImageStatus:
    entry = job.key.entry_turn
    if job.status == "ready":
        return SceneImageReady(
            entry_turn=entry,
            image_url=f"/api/game/sessions/{job.key.session_id}/scene-images/{entry}/content",
        )
    if job.status == "fallback":
        return SceneImageFallback(entry_turn=entry, reason=job.failure or "unavailable")
    return SceneImagePending(entry_turn=entry)


class SceneImageState(GameModel):
    session_id: str
    scene_image: SceneImageStatus


class EndingArchiveItem(GameModel):
    session_id: str
    chapter_id: str
    ending_code: str
    ending_title: str
    epilogue: str | None = None
    real_history_diff: str | None = None
    ended_at: datetime
    scene_image: SceneImageStatus | None


class EndingArchiveResponse(GameModel):
    items: list[EndingArchiveItem] = Field(default_factory=list)
