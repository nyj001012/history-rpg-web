from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from json import dumps
from typing import TYPE_CHECKING, Protocol

from ..chapter.image_style import ImageStyleId
from ..documents.scene_images import (
    SceneAppearanceDocument,
    SceneImageInputDocument,
    SceneImageJobDocument,
    SceneImageKeyDocument,
    SceneImageClaimDocument,
    SceneImageFailure,
    ScenePersonaAttributeDocument,
)
if TYPE_CHECKING:
    from .game_session import GameSession


def freeze_appearance(session: "GameSession") -> SceneAppearanceDocument:
    return SceneAppearanceDocument(attributes=[
        ScenePersonaAttributeDocument(key=item.key, value=item.value) for item in session.persona
    ])


class Playthrough:
    """Own the scene transitions recorded on a playthrough."""

    @staticmethod
    def confirm_scene(session: "GameSession", entry_turn: int, scene_id: int, narrative: str,
                      appearance: SceneAppearanceDocument, enabled: bool,
                      image_style_id: ImageStyleId | None = None) -> SceneImageJobDocument:
        style = {"image_style_id": image_style_id} if image_style_id is not None else {}
        return SceneImageJobDocument(
            key=SceneImageKeyDocument(session_id=session.session_id, entry_turn=entry_turn),
            input=SceneImageInputDocument(
                chapter_id=session.chapter.chapter_id,
                era=session.chapter.image_era,
                place=session.chapter.image_place,
                scene_id=scene_id,
                narrative=narrative,
                persona=freeze_appearance(session).attributes,
                appearance=appearance,
                **style,
            ),
            status="queued" if enabled else "fallback",
            failure=None if enabled else "unavailable",
        )

    @staticmethod
    def claim_scene(job: SceneImageJobDocument, claim: SceneImageClaimDocument,
                    reserved: int, limit: int) -> SceneImageJobDocument | None:
        if reserved >= limit:
            return None
        return job.model_copy(update={"status": "claimed", "claim": claim})

    @staticmethod
    def complete_scene(job: SceneImageJobDocument, image_id: str | None,
                       failure: SceneImageFailure | None) -> SceneImageJobDocument:
        return job.model_copy(update={
            "status": "ready" if image_id else "fallback",
            "image_id": image_id,
            "failure": failure,
        })


@dataclass(frozen=True)
class SceneImageGenerationRequest:
    input: SceneImageInputDocument
    model: str
    prompt_version: str
    image_rules: tuple[str, ...]
    image_style_id: ImageStyleId
    reference_data: bytes | None = None
    reference_media_type: str | None = None

    def input_hash(self, reference_hash: str | None) -> str:
        payload = {
            "scene": self.input.model_dump(mode="json", exclude={"image_style_id"}),
            "model": self.model,
            "prompt_version": self.prompt_version,
            "image_rules": self.image_rules,
            "reference_hash": reference_hash,
        }
        encoded = dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    media_type: str


class SceneImageGenerator(Protocol):
    async def generate(self, request: SceneImageGenerationRequest) -> GeneratedImage: ...


def utc_date(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
