import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, ValidationError
from pymongo.errors import PyMongoError

from .application.historical_sources import HistoricalSourceWindow
from .application.scene_image_service import SceneImageService
from .domain.chapter.constants import CHAPTERS
from .domain.session.game_session import GameSession, TurnRecord
from .domain.session.status_report import PlayerStatusReport
from .infrastructure.historical_source_store import turn_sources
from .scene_image_routes import GUEST_COOKIE
from .schemas.common import Choices, GameModel, NonEmptyText, SceneId
from .schemas.persona import Persona, PlayerStats, Score
from .schemas.responses import Error, SourceProgress
from .schemas.scene_images import SceneEntryTurn, SceneImageFallback, SceneImageStatus


_LOGGER = logging.getLogger(__name__)
_PRIVATE = {"Cache-Control": "private, no-store"}
router = APIRouter(prefix="/api/game")


class ResumeHistoryEntry(GameModel):
    turn: int = Field(ge=1)
    narrative: NonEmptyText
    choices: Choices
    player_input: str | None
    trust_delta: int | None


class ResumedSession(GameModel):
    session_id: NonEmptyText
    chapter_id: NonEmptyText
    turn: int = Field(ge=1)
    max_turn: int = Field(gt=0)
    scene_id: SceneId
    asset_key: str
    narrative: NonEmptyText
    choices: Choices
    current_trust: Score
    persona: Persona
    stats: PlayerStats
    report: PlayerStatusReport
    source_progress: SourceProgress | None = None
    scene_entry_turn: SceneEntryTurn | None
    scene_image: SceneImageStatus | None
    scene_images: list[SceneImageStatus] = Field(default_factory=list)


class NoSavedGame(GameModel):
    status: Literal["no_save"] = "no_save"


class SavedGameLoaded(GameModel):
    status: Literal["loaded"] = "loaded"
    saved_turn: int = Field(ge=1)
    session: ResumedSession
    history: list[ResumeHistoryEntry]


ResumeGameResponse = Annotated[
    NoSavedGame | SavedGameLoaded, Field(discriminator="status")
]


def _resume_history(session: GameSession, records: list[TurnRecord]) -> list[ResumeHistoryEntry]:
    opening = session.first_scene
    if opening is None or [record.turn for record in records] != list(range(2, session.turn + 1)):
        raise ValueError("저장된 회차의 확정 이력을 읽을 수 없습니다.")
    history = [ResumeHistoryEntry(
        turn=1, narrative=opening.narrative, choices=opening.choices,
        player_input=None, trust_delta=None,
    )]
    history.extend(
        ResumeHistoryEntry(
            turn=record.turn, narrative=record.response.narrative,
            choices=record.response.choices, player_input=record.player_input,
            trust_delta=record.response.trust_delta,
        )
        for record in records
    )
    return history


async def _scene_images(
    service: SceneImageService | None, owner_id: str, session: GameSession,
) -> list[SceneImageStatus]:
    entry = session.scene_entry_turn
    if service is None:
        return []
    try:
        images = await service.list_scene_statuses(owner_id, session.session_id)
    except (PyMongoError, ValidationError) as error:
        _LOGGER.warning("불러온 장면 이미지 조회 실패 (%s)", type(error).__name__)
        return [SceneImageFallback(entry_turn=entry, reason="unavailable")] if entry is not None else []
    return [image for image in images if image.entry_turn <= session.turn]


def _source_progress(window: HistoricalSourceWindow) -> SourceProgress | None:
    if window.focus is None or window.total <= 0:
        return None
    return SourceProgress(
        sequence=window.focus.sequence, total=window.total, title=window.focus.title,
    )


def _loaded_game(
    session: GameSession, records: list[TurnRecord], images: list[SceneImageStatus],
    source_progress: SourceProgress | None = None,
) -> SavedGameLoaded:
    history = _resume_history(session, records)
    latest = records[-1].response if records else session.first_scene
    report = session.reports.get(session.turn)
    if latest is None or report is None:
        raise ValueError("저장된 회차의 현재 상태를 읽을 수 없습니다.")
    return SavedGameLoaded(
        saved_turn=session.turn,
        session=ResumedSession(
            session_id=session.session_id, chapter_id=session.chapter.chapter_id,
            turn=session.turn, max_turn=session.max_turn, scene_id=session.scene_id,
            asset_key=latest.asset_key, narrative=latest.narrative, choices=latest.choices,
            current_trust=session.current_trust, persona=session.persona, stats=session.stats,
            report=report, source_progress=source_progress,
            scene_entry_turn=session.scene_entry_turn,
            scene_image=next((image for image in images if image.entry_turn == session.scene_entry_turn), None),
            scene_images=images,
        ),
        history=history,
    )


@router.get(
    "/chapters/{chapter_id}/savepoint",
    response_model=ResumeGameResponse,
    responses={404: {"model": Error}, 503: {"model": Error}},
    operation_id="resumeChapter",
)
async def resume_chapter(chapter_id: str, request: Request, response: Response) -> ResumeGameResponse:
    response.headers.update(_PRIVATE)
    if chapter_id not in CHAPTERS:
        raise HTTPException(404, detail="chapter_not_found", headers=_PRIVATE)

    store = request.app.state.game_sessions
    service: SceneImageService | None = request.app.state.scene_images
    try:
        guest = request.cookies.get(GUEST_COOKIE)
        owner_id = await service.store.find_guest(guest) if service else store.find_guest(guest)
        if owner_id is None:
            return NoSavedGame()
        result = await store.resume_saved_game(owner_id, chapter_id)
        if result is None:
            return NoSavedGame()
        session, records = result
        images = await _scene_images(service, owner_id, session)
        source_window = await turn_sources(
            request.app.state.historical_sources, session.chapter, session.turn,
            max_turn=session.max_turn,
        )
        return _loaded_game(session, records, images, _source_progress(source_window))
    except (PyMongoError, ValueError, KeyError, TypeError):
        _LOGGER.warning("저장된 회차 불러오기 실패")
        raise HTTPException(503, detail="resume_unavailable", headers=_PRIVATE) from None
