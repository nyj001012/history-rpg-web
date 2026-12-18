import asyncio
import base64
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import httpx

from ..domain.session.scene_images import GeneratedImage, SceneImageGenerationRequest
from ..domain.chapter.config import ChapterConfig
from ..domain.documents.scene_images import MAX_SCENE_IMAGE_BYTES
from .image_validation import valid_image

_PROMPT_DIR = Path(__file__).resolve().parents[3] / "prompts" / "assets"


@dataclass(frozen=True)
class ChapterImageStyle:
    style_id: str
    text: str
    prompt_version: str


@dataclass(frozen=True)
class SceneImageInstructions:
    instruction: str
    slots: Mapping[int, str]
    chapter_styles: Mapping[str, ChapterImageStyle]


def _text_block(markdown: str) -> str:
    _, start, rest = markdown.partition("```text\n")
    block, end, _ = rest.partition("\n```")
    if not start or not end or not block.strip():
        raise ValueError("Missing image prompt block")
    return block.strip()


def load_scene_instruction(
    chapters: Mapping[str, ChapterConfig], *, prompt_dir: Path | None = None
) -> SceneImageInstructions:
    directory = prompt_dir or _PROMPT_DIR
    instruction = (directory / "game_scene_image.md").read_text(encoding="utf-8").strip()
    scenes = (directory / "scenes.md").read_text(encoding="utf-8")
    sections = re.split(r"(?m)^## (\d{2})\. .*$", scenes)[1:]
    slots = {
        int(number): _text_block(section)
        for number, section in zip(sections[::2], sections[1::2], strict=True)
    }
    if len(sections) != 20 or set(slots) != set(range(1, 11)):
        raise ValueError("Expected exactly one image prompt for each scene slot 01 through 10")
    style_dir = (directory / "styles").resolve()
    loaded = {}
    chapter_styles = {}
    for chapter_id, chapter in chapters.items():
        style_id = chapter.image_style_id
        try:
            if not isinstance(style_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", style_id):
                raise ValueError("Invalid style ID")
            if style_id not in loaded:
                path = (style_dir / (style_id + ".md")).resolve()
                if not path.is_relative_to(style_dir):
                    raise ValueError("Style path outside directory")
                markdown = path.read_text(encoding="utf-8")
                if len(re.findall(r"(?m)^```text\s*$", markdown)) != 1:
                    raise ValueError("Expected one text block")
                block = re.search(r"(?m)^```text\s*\n(.*?)^\s*```\s*$", markdown, re.DOTALL)
                if block is None or not block.group(1).strip():
                    raise ValueError("Missing image prompt block")
                style = block.group(1).strip()
                version = sha256(json.dumps([instruction, style, slots], sort_keys=True).encode()).hexdigest()
                loaded[style_id] = ChapterImageStyle(style_id, style, version)
            chapter_styles[chapter_id] = loaded[style_id]
        except (OSError, UnicodeError, ValueError, RuntimeError) as error:
            raise ValueError(f"Invalid image style for chapter {chapter_id}") from error
    return SceneImageInstructions(instruction, MappingProxyType(slots), MappingProxyType(chapter_styles))


class OpenAISceneImageGenerator:
    def __init__(self, client: httpx.AsyncClient, instruction: SceneImageInstructions) -> None:
        self.client = client
        self.instruction = instruction

    async def generate(self, request: SceneImageGenerationRequest) -> GeneratedImage:
        scene = request.input
        setting = ", ".join(part for part in (scene.place, scene.era) if part)
        slot = self.instruction.slots[scene.scene_id].replace("{historical_setting}", setting)
        prompt = "\n\n".join((
            self.instruction.instruction,
            f"Required visual style:\n{self.instruction.chapter_styles[scene.chapter_id].text}",
            f"Scene slot composition and palette:\n{slot}",
            "Chapter rules:\n" + "\n".join(request.image_rules),
            "Scene data (JSON):\n" + json.dumps(scene.model_dump(mode="json"), ensure_ascii=False),
        ))
        payload = {
            "model": request.model,
            "prompt": prompt,
            "n": 1,
            "size": "1280x720",
            "quality": "low",
            "output_format": "webp",
        }
        if request.model.startswith(("gpt-image-2.6-flare", "gpt-image-2.6-sunburst")):
            payload["complexity"] = "low"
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
