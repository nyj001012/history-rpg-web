from io import BytesIO
from struct import unpack_from
from zlib import crc32

from PIL import Image, UnidentifiedImageError

from ..domain.documents.scene_images import MAX_SCENE_IMAGE_BYTES

_MAX_SIDE = 4096
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG_FRAMES = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _dimensions_ok(width: int, height: int) -> bool:
    return 1 <= width <= _MAX_SIDE and 1 <= height <= _MAX_SIDE


def _png_ok(data: bytes) -> bool:
    if len(data) < 33 or not data.startswith(_PNG) or data[8:16] != b"\x00\x00\x00\rIHDR":
        return False
    if not _dimensions_ok(*unpack_from(">II", data, 16)):
        return False
    offset = 8
    has_data = False
    while offset + 12 <= len(data):
        size, kind = unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        if end + 4 > len(data):
            return False
        if crc32(data[offset + 4:end]) != unpack_from(">I", data, end)[0]:
            return False
        if kind == b"IEND":
            return has_data and size == 0 and end + 4 == len(data)
        has_data = has_data or (kind == b"IDAT" and size > 0)
        offset = end + 4
    return False


def _jpeg_ok(data: bytes) -> bool:
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        return False
    offset = 2
    frame = False
    while offset + 4 <= len(data) and data[offset] == 0xFF:
        offset += 1
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset + 3 > len(data):
            return False
        marker = data[offset]
        size = unpack_from(">H", data, offset + 1)[0]
        end = offset + 1 + size
        if size < 2 or end > len(data):
            return False
        if marker in _JPEG_FRAMES:
            if size < 8 or not _dimensions_ok(*unpack_from(">HH", data, offset + 4)):
                return False
            frame = True
        if marker == 0xDA:
            return frame and end + 2 < len(data)
        offset = end
    return False


def _webp_ok(data: bytes) -> bool:
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    if unpack_from("<I", data, 4)[0] + 8 != len(data):
        return False
    offset = 12
    image = False
    while offset + 8 <= len(data):
        kind, size = unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + (size % 2)
        if offset > len(data):
            return False
        if kind == b"VP8X":
            if size != 10 or data[start] & 0x02:
                return False
            width = int.from_bytes(data[start + 4:start + 7], "little") + 1
            height = int.from_bytes(data[start + 7:start + 10], "little") + 1
            if not _dimensions_ok(width, height):
                return False
        elif kind == b"VP8 ":
            if size < 10 or data[start + 3:start + 6] != b"\x9d\x01\x2a":
                return False
            width, height = unpack_from("<HH", data, start + 6)
            image = _dimensions_ok(width & 0x3FFF, height & 0x3FFF)
        elif kind == b"VP8L":
            if size < 5 or data[start] != 0x2F:
                return False
            packed = unpack_from("<I", data, start + 1)[0]
            image = _dimensions_ok((packed & 0x3FFF) + 1, ((packed >> 14) & 0x3FFF) + 1)
    return image and offset == len(data)


def valid_image(data: bytes, media_type: str) -> bool:
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_SCENE_IMAGE_BYTES:
        return False
    validator = {"image/png": _png_ok, "image/jpeg": _jpeg_ok, "image/webp": _webp_ok}.get(media_type)
    if validator is None or not validator(data):
        return False
    try:
        image_format = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[media_type]
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            if image.format != image_format:
                return False
            if not _dimensions_ok(*image.size) or getattr(image, "n_frames", 1) != 1:
                return False
            image.load()
        return True
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False
