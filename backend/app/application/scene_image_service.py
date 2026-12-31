import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

from ..config import SceneImageSettings
from ..domain.chapter.constants import CHAPTERS
from ..domain.chapter.image_style import ImageStyleId
from ..domain.documents.scene_images import (
    SceneImageClaimDocument,
    SceneImageKeyDocument,
    StoredSceneImageDocument,
)
from ..domain.session.scene_images import (
    SceneImageGenerationRequest,
    SceneImageGenerator,
    utc_date,
)
from ..infrastructure.image_validation import valid_image
from ..infrastructure.scene_image_store import SceneImageStore, SceneWork
from ..schemas.scene_images import (
    EndingArchiveItem,
    EndingArchiveResponse,
    SceneImageFallback,
    SceneImageState,
    SceneImageStatus,
    scene_image_status,
)

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ..infrastructure.openai_images import SceneImageInstructions


class SceneImageService:
    def __init__(
        self,
        store: SceneImageStore,
        generator: SceneImageGenerator | None,
        settings: SceneImageSettings,
        instructions: "SceneImageInstructions",
    ) -> None:
        self.store = store
        self._generator = generator
        self._settings = settings
        self._instructions = instructions

    async def run(self) -> None:
        while True:
            try:
                if await self.process_next_scene(datetime.now(UTC)):
                    continue
            except Exception as error:
                _LOGGER.warning("장면 이미지 작업 조회 또는 저장 실패 (%s)", type(error).__name__)
            await asyncio.sleep(0.2)

    async def process_next_scene(self, now: datetime) -> bool:
        work = await self.store.next_scene_work(now)
        if work is None:
            return False
        if work.job.claim is not None:
            await self._recover(work, now)
            return True
        if self._generator is None:
            await self.store.complete_scene(work, now, failure="unavailable")
            return True

        scene = work.job.input
        chapter = CHAPTERS.get(scene.chapter_id)
        if "image_style_id" in scene.model_fields_set:
            style_id = ImageStyleId.parse(scene.image_style_id)
            style = self._instructions.style_for(style_id) if style_id is not None else None
        else:
            style = self._instructions.chapter_styles.get(scene.chapter_id)
        if chapter is None or style is None:
            _LOGGER.warning("대기 작업의 챕터 화풍 설정 오류 (%s)", scene.chapter_id)
            await self.store.complete_scene(work, now, failure="unavailable")
            return True
        reference = (
            await self.store.load_image(work.owner_id, work.reference_id) if work.reference_id else None
        )
        request = SceneImageGenerationRequest(
            input=work.job.input,
            model=self._settings.model,
            prompt_version=style.prompt_version,
            image_rules=chapter.image_rules,
            image_style_id=style.style_id,
            reference_data=reference.data if reference else None,
            reference_media_type=reference.media_type if reference else None,
        )
        input_hash = request.input_hash(reference.content_hash if reference else None)
        cached = await self.store.find_ready(work.owner_id, input_hash)
        if cached is not None:
            await self.store.complete_scene(work, now, image_id=cached.id)
            return True

        claim_start = datetime.now(UTC)
        claim = SceneImageClaimDocument(
            token=uuid4().hex,
            expires_at=claim_start + timedelta(seconds=self._settings.timeout_seconds + 30),
            model=request.model,
            prompt_version=request.prompt_version,
            input_hash=input_hash,
            reference_image_id=work.reference_id,
        )
        result = await self.store.claim_scene(work, claim, self._settings.request_limit, claim_start)
        if result != "claimed":
            return result != "conflict"
        claimed_work = replace(work, job=work.job.model_copy(update={"status": "claimed", "claim": claim}))
        await self._generate(claimed_work, claim, request)
        return True

    async def _generate(
        self, work: SceneWork, claim: SceneImageClaimDocument, request: SceneImageGenerationRequest
    ) -> None:
        assert self._generator is not None
        try:
            async with asyncio.timeout(self._settings.timeout_seconds) as deadline:
                result = await self._generator.generate(request)
            if deadline.expired():
                raise TimeoutError("The image model exceeded the allotted time")
            if not await asyncio.to_thread(valid_image, result.data, result.media_type):
                raise ValueError("Invalid image response")
        except Exception as error:
            _LOGGER.warning("장면 이미지 생성 실패 (%s)", type(error).__name__)
            await self.store.complete_scene(work, datetime.now(UTC), failure="generation_failed")
            return
        if datetime.now(UTC) >= claim.expires_at:
            return
        image = StoredSceneImageDocument(
            id=uuid4().hex,
            owner_id=work.owner_id,
            input_hash=claim.input_hash,
            content_hash=sha256(result.data).hexdigest(),
            data=result.data,
            media_type=result.media_type,
        )
        stored = await self.store.save_image(image)
        await self.store.complete_scene(work, datetime.now(UTC), image_id=stored.id)

    async def _recover(self, work: SceneWork, now: datetime) -> None:
        claim = work.job.claim
        assert claim is not None
        if utc_date(claim.expires_at) > now:
            return
        ref = await self.store.find_ready(work.owner_id, claim.input_hash)
        image = await self.store.load_image(work.owner_id, ref.id) if ref else None
        if image and await asyncio.to_thread(valid_image, image.data, image.media_type):
            await self.store.complete_scene(work, now, image_id=image.id, recover_expired=True)
        else:
            await self.store.complete_scene(work, now, failure="generation_failed", recover_expired=True)

    async def read_scene_status(
        self, owner_id: str, key: SceneImageKeyDocument
    ) -> SceneImageState | None:
        job = await self.store.get_scene_image(owner_id, key)
        return SceneImageState(session_id=key.session_id, scene_image=scene_image_status(job)) if job else None

    async def list_scene_statuses(self, owner_id: str, session_id: str) -> list[SceneImageStatus]:
        jobs = await self.store.list_scene_images(owner_id, session_id)
        return [scene_image_status(job) for job in jobs]

    async def read_scene_content(
        self, owner_id: str, key: SceneImageKeyDocument
    ) -> StoredSceneImageDocument | None:
        job = await self.store.get_scene_image(owner_id, key)
        if job is None or job.status != "ready" or job.image_id is None:
            return None
        return await self.store.load_image(owner_id, job.image_id)

    async def list_endings(self, owner_id: str) -> EndingArchiveResponse:
        items = []
        for record, job in await self.store.list_committed(owner_id):
            entry = record.ending_scene_entry_turn
            status = None
            if entry is not None:
                status = scene_image_status(job) if job else SceneImageFallback(
                    entry_turn=entry, reason="unavailable",
                )
            items.append(EndingArchiveItem(
                session_id=record.playthrough_id,
                chapter_id=record.chapter_id,
                ending_code=record.ending_code,
                ending_title=record.ending_title,
                epilogue=record.epilogue,
                real_history_diff=record.real_history_diff,
                ended_at=utc_date(record.cleared_at),
                scene_image=status,
            ))
        return EndingArchiveResponse(items=items)
