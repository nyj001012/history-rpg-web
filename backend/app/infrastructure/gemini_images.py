from hashlib import sha256
from json import dumps
from pathlib import Path

from google import genai
from google.genai import types

from ..domain.session.scene_images import GeneratedImage, SceneImageGenerationRequest

_PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "assets" / "game_scene_image.md"


def load_scene_instruction() -> tuple[str, str]:
    instruction = _PROMPT_PATH.read_text(encoding="utf-8")
    return instruction, sha256(instruction.encode()).hexdigest()


def create_image_client(api_key: str, timeout_seconds: float) -> genai.Client:
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=int(timeout_seconds * 1000), retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


class GeminiSceneImageGenerator:
    def __init__(self, client: genai.Client, instruction: str) -> None:
        self._client = client
        self._instruction = instruction

    async def generate(self, request: SceneImageGenerationRequest) -> GeneratedImage:
        rules = "\n".join(request.image_rules)
        scene = dumps(request.input.model_dump(mode="json"), ensure_ascii=False)
        prompt = f"{self._instruction}\nChapter rules:\n{rules}\n\nScene data (JSON):\n{scene}"
        parts = [types.Part.from_text(text=prompt)]
        if request.reference_data is not None and request.reference_media_type:
            parts.append(types.Part.from_bytes(
                data=request.reference_data, mime_type=request.reference_media_type,
            ))
        result = await self._client.aio.models.generate_content(
            model=request.model,
            contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(aspect_ratio="16:9", image_size="1K"),
            ),
        )
        for candidate in result.candidates or ():
            for part in (candidate.content.parts or ()) if candidate.content else ():
                blob = part.inline_data
                if blob and blob.data and blob.mime_type:
                    return GeneratedImage(blob.data, blob.mime_type)
        raise ValueError("The image model returned no image")
