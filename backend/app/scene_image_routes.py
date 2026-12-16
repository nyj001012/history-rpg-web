from fastapi import APIRouter, HTTPException, Request, Response
from pymongo.errors import PyMongoError

from .application.scene_image_service import SceneImageService
from .domain.documents.scene_images import SceneEntryTurn, SceneImageKeyDocument
from .schemas.responses import Error
from .schemas.scene_images import EndingArchiveResponse, SceneImageState


GUEST_COOKIE = "history_rpg_guest"
_PRIVATE = {"Cache-Control": "private, no-store"}
_MIME_TYPES = ("image/png", "image/jpeg", "image/webp")
router = APIRouter(prefix="/api/game")


def _not_found() -> HTTPException:
    return HTTPException(404, detail="Not Found", headers=_PRIVATE)


@router.get(
    "/sessions/{session_id}/scene-images/{entry_turn}",
    responses={404: {"model": Error}},
    operation_id="readSceneImageStatus",
)
async def get_image_status(
    request: Request, response: Response, session_id: str, entry_turn: SceneEntryTurn,
) -> SceneImageState:
    service: SceneImageService | None = request.app.state.scene_images
    if service is None or not (owner := await service.store.find_guest(request.cookies.get(GUEST_COOKIE))):
        raise _not_found()
    key = SceneImageKeyDocument(session_id=session_id, entry_turn=entry_turn)
    state = await service.read_scene_status(owner, key)
    if state is None:
        raise _not_found()
    response.headers.update(_PRIVATE)
    return state


@router.get(
    "/sessions/{session_id}/scene-images/{entry_turn}/content",
    response_class=Response,
    responses={
        200: {"content": {
            mime: {"schema": {"type": "string", "format": "binary"}} for mime in _MIME_TYPES
        }},
        404: {"model": Error},
    },
    operation_id="readSceneImageContent",
)
async def get_image_content(request: Request, session_id: str, entry_turn: SceneEntryTurn) -> Response:
    service: SceneImageService | None = request.app.state.scene_images
    if service is None or not (owner := await service.store.find_guest(request.cookies.get(GUEST_COOKIE))):
        raise _not_found()
    key = SceneImageKeyDocument(session_id=session_id, entry_turn=entry_turn)
    image = await service.read_scene_content(owner, key)
    if image is None:
        raise _not_found()
    return Response(
        image.data, media_type=image.media_type,
        headers={**_PRIVATE, "X-Content-Type-Options": "nosniff"},
    )


@router.get("/endings", responses={503: {"model": Error}}, operation_id="listEndings")
async def get_endings(request: Request, response: Response) -> EndingArchiveResponse:
    response.headers.update(_PRIVATE)
    service: SceneImageService | None = request.app.state.scene_images
    try:
        if service is not None and (owner := await service.store.find_guest(request.cookies.get(GUEST_COOKIE))):
            return await service.list_endings(owner)
    except PyMongoError:
        raise HTTPException(503, detail="Ending archive unavailable", headers=_PRIVATE) from None
    return EndingArchiveResponse()
