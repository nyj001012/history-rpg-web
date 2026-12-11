from pathlib import Path
from re import fullmatch
from threading import Lock
from typing import AbstractSet


DEFAULT_ASSET_KEY = "default_scene_08"
REGISTERED_ASSET_KEYS: set[str] = set()
_REGISTERED_PATHS: dict[str, Path] = {}
_REGISTRY_LOCK = Lock()
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def build_asset_key(chapter_id: str, scene_id: int, variant: str | None = None) -> str:
    base_key = f"{chapter_id}_scene_{scene_id:02d}"
    if variant is None or not variant.strip():
        return base_key
    if fullmatch(r"[a-z0-9_]+", variant) is None:
        raise ValueError("Invalid scene asset variant")
    return f"{base_key}_{variant}"


def resolve_asset_key(
    chapter_id: str,
    scene_id: int,
    available_assets: AbstractSet[str] = REGISTERED_ASSET_KEYS,
    variant: str | None = None,
) -> str:
    if variant is not None and variant.strip():
        try:
            variant_key = build_asset_key(chapter_id, scene_id, variant)
        except ValueError:
            pass
        else:
            if variant_key in available_assets:
                return variant_key

    candidates = (
        build_asset_key(chapter_id, scene_id),
        build_asset_key(chapter_id, 8),
        build_asset_key(chapter_id, 1),
        build_asset_key("default", scene_id),
    )
    for candidate in candidates:
        if candidate in available_assets:
            return candidate
    return DEFAULT_ASSET_KEY


def _has_png(path: Path) -> bool:
    try:
        if path.is_file():
            with path.open("rb") as image:
                return image.read(len(_PNG_SIGNATURE)) == _PNG_SIGNATURE
    except OSError:
        return False
    return False


def record_asset_generation_result(asset_key: str, png_path: Path | None) -> None:
    """Register a published PNG, or record a generation or publication failure."""
    with _REGISTRY_LOCK:
        if (
            png_path is not None
            and png_path.name == f"{asset_key}.png"
            and _has_png(png_path)
        ):
            _REGISTERED_PATHS[asset_key] = png_path
            REGISTERED_ASSET_KEYS.add(asset_key)
            return

        previous_path = _REGISTERED_PATHS.get(asset_key)
        if previous_path is None or not _has_png(previous_path):
            _REGISTERED_PATHS.pop(asset_key, None)
            REGISTERED_ASSET_KEYS.discard(asset_key)


_PUBLIC_SCENES = Path(__file__).resolve().parents[4] / "frontend/public/assets/scenes"
for _png_path in _PUBLIC_SCENES.glob("*.png"):
    record_asset_generation_result(_png_path.stem, _png_path)
