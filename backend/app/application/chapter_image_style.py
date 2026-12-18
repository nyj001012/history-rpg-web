from collections.abc import Awaitable, Callable

from ..domain.chapter.image_style import ChapterImageStyleSelection, ImageStyleId, Unregistered, Valid


class ChapterNotRegistered(Exception):
    pass


class ChapterImageStyleUnavailable(Exception):
    pass


async def resolve_start_image_style(
    chapter_id: str,
    read_image_style: Callable[[str], Awaitable[ChapterImageStyleSelection]],
    style_available: Callable[[ImageStyleId], bool],
) -> ImageStyleId:
    selection = await read_image_style(chapter_id)
    if isinstance(selection, Unregistered):
        raise ChapterNotRegistered
    if not isinstance(selection, Valid) or not style_available(selection.style_id):
        raise ChapterImageStyleUnavailable
    return selection.style_id
