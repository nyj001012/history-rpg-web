import asyncio
import base64
import json
from hashlib import sha256
from pathlib import Path

import httpx

from ..domain.session.scene_images import GeneratedImage, SceneImageGenerationRequest
from ..domain.documents.scene_images import MAX_SCENE_IMAGE_BYTES
from .image_validation import valid_image

_PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "assets" / "game_scene_image.md"


def load_scene_instruction() -> tuple[str, str]:
    instruction = _PROMPT_PATH.read_text(encoding="utf-8")
    return instruction, sha256(instruction.encode()).hexdigest()


class OpenAISceneImageGenerator:
    def __init__(self, client: httpx.AsyncClient, instruction: str) -> None:
        self.client = client
        self.instruction = instruction

    async def generate(self, request: SceneImageGenerationRequest) -> GeneratedImage:
        prompt = (f"{self.instruction}\nChapter rules:\n" + "\n".join(request.image_rules)
                  + "\nScene data (JSON):\n" + json.dumps(request.input.model_dump(mode="json"), ensure_ascii=False))
        payload = {"model": request.model, "prompt": prompt, "n": 1,
                   "size": "1536x864", "output_format": "webp"}
        if request.reference_data is None:
            response = await self.client.post("images/generations", json=payload)
        else:
            media_type = request.reference_media_type
            extensions = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
            if media_type not in extensions or not await asyncio.to_thread(valid_image, request.reference_data, media_type):
                raise ValueError("Invalid reference image")
            payload["prompt"] += "\nKeep the protagonist's appearance while following the new scene."
            response = await self.client.post("images/edits", data=payload, files={
                "image[]": (f"reference.{extensions[media_type]}", request.reference_data, media_type),
            })
        response.raise_for_status()
        encoded = response.json()["data"][0]["b64_json"]
        if not isinstance(encoded, str) or len(encoded) > 5_592_408:
            raise ValueError("Invalid image response")
        data = base64.b64decode(encoded, validate=True)
        if not 0 < len(data) <= MAX_SCENE_IMAGE_BYTES:
            raise ValueError("Invalid image response")
        return GeneratedImage(data, "image/webp")
