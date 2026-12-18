import re
from dataclasses import dataclass
from typing import Literal


class ImageStyleId(str):
    def __new__(cls, value: object) -> "ImageStyleId":
        if type(value) not in (str, cls) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError("Invalid image style ID")
        return super().__new__(cls, value)

    @classmethod
    def parse(cls, value: object) -> "ImageStyleId | None":
        try:
            return cls(value)
        except ValueError:
            return None


@dataclass(frozen=True)
class Valid:
    style_id: ImageStyleId


@dataclass(frozen=True)
class Unregistered:
    pass


@dataclass(frozen=True)
class Invalid:
    reason: Literal["missing", "malformed"]


ChapterImageStyleSelection = Valid | Unregistered | Invalid
