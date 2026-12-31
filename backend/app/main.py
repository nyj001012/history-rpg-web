import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial

from fastapi import FastAPI, HTTPException, Request, Response
from pymongo.errors import PyMongoError

from .application.chapter_image_style import (
    ChapterImageStyleUnavailable,
    ChapterNotRegistered,
    resolve_start_image_style,
)
from .application.game_save import SaveResultCode, after_turn_confirmed, save_confirmed_turn
from .application.gm_turn import GMProvider, GMTurnContext, get_gm_decision
from .application.historical_sources import HistoricalSourceWindow, source_stage
from .application.opening import get_opening
from .application.scene_image_service import SceneImageService
from .application.stage_summary import EndingEpilogueGenerator, StageSummarizer, StageSummaryOutput
from .config import OpenAISettings, MongoSettings, SceneImageSettings
from .domain.chapter.constants import CHAPTERS
from .domain.documents.scene_images import SceneImageKeyDocument
from .domain.session.exceptions import SessionEnded, SessionNotFound
from .domain.session.scene_images import SceneImageGenerator
from .infrastructure.openai_compatible import (
    GMTransport,
    OpenAICompatibleProvider,
    create_openai_compatible_client,
    create_openai_compatible_transport,
)
from .infrastructure.historical_source_store import (
    HistoricalSourceStore, opening_sources, read_turn_part_order, turn_sources,
)
from .infrastructure.openai_images import (
    OpenAISceneImageGenerator,
    load_scene_instruction,
)
from .infrastructure.mongo_session_store import MongoSessionStore, TurnRewound
from .infrastructure.mongodb import create_mongo_client, get_database
from .infrastructure.mongodb_indexes import ensure_indexes
from .infrastructure.session_store import SessionStore
from .infrastructure.scene_image_store import SceneImageStore
from .logger import configure_logging
from .resume_routes import router as resume_router
from .scene_image_routes import GUEST_COOKIE, router as scene_image_router
from .schemas.game_save import (
    AutomaticSaved, AutomaticSaveFailed, EndingArchived, EndingArchiveFailed,
    ManualSaved, ManualSaveRequest, ManualSaveResponse, SaveConflict, SaveFailed,
    SaveNotAttempted, SaveNotFound, TurnSaveOutcome,
)
from .schemas.requests import StartRequest, TurnRequest
from .schemas.responses import EndingDetail, Error, SourceProgress, StartResponse, TurnResponse
from .schemas.scene_images import SceneImageFallback, SceneImageStatus


_LOGGER = logging.getLogger(__name__)
_TURN_SAVE_RESPONSES: dict[SaveResultCode, TurnSaveOutcome] = {
    SaveResultCode.NOT_ATTEMPTED: SaveNotAttempted(),
    SaveResultCode.AUTOMATIC_SAVED: AutomaticSaved(),
    SaveResultCode.AUTOMATIC_PART_DETECTION_FAILED: AutomaticSaveFailed(stage="part_detection"),
    SaveResultCode.AUTOMATIC_SNAPSHOT_FAILED: AutomaticSaveFailed(stage="snapshot"),
    SaveResultCode.AUTOMATIC_WRITE_FAILED: AutomaticSaveFailed(stage="write"),
    SaveResultCode.ENDING_ARCHIVED: EndingArchived(),
    SaveResultCode.ENDING_SNAPSHOT_FAILED: EndingArchiveFailed(stage="snapshot"),
    SaveResultCode.ENDING_ARCHIVE_FAILED: EndingArchiveFailed(stage="archive"),
    SaveResultCode.ENDING_CLEANUP_FAILED: EndingArchiveFailed(stage="cleanup"),
}


def health() -> dict[str, str]:
    return {"status": "ok"}


def _source_progress(window: HistoricalSourceWindow) -> SourceProgress | None:
    if window.focus is None or window.total <= 0:
        return None
    return SourceProgress(
        sequence=window.focus.sequence, total=window.total, title=window.focus.title,
    )


async def _committed_image_status(
    service: SceneImageService, owner_id: str, key: SceneImageKeyDocument,
) -> SceneImageStatus | None:
    try:
        state = await service.read_scene_status(owner_id, key)
    except PyMongoError as error:
        _LOGGER.warning("확정 장면의 이미지 조회 실패 (%s)", type(error).__name__)
        return SceneImageFallback(entry_turn=key.entry_turn, reason="unavailable")
    return state.scene_image if state is not None else None


def create_app(
    gm_transport: GMTransport | None = None, opening_transport: GMTransport | None = None,
    *, scene_image_generator: SceneImageGenerator | None = None,
    stage_summary_transport: GMTransport | None = None,
    ending_epilogue_transport: GMTransport | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(server: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        settings = OpenAISettings.from_environment()
        mongo_settings = MongoSettings.from_environment()
        mongo_client = create_mongo_client(mongo_settings) if mongo_settings.uri else None
        server.state.scene_images = None
        try:
            if mongo_client is None:
                server.state.game_sessions = SessionStore()
                server.state.historical_sources = None
            else:
                database = get_database(mongo_client, mongo_settings)
                await ensure_indexes(database)
                server.state.historical_sources = HistoricalSourceStore(database)

            async with AsyncExitStack() as stack:
                workers = ()
                if mongo_client is not None:
                    image_settings = SceneImageSettings.from_environment()
                    instruction = load_scene_instruction(CHAPTERS)
                    generator = scene_image_generator
                    if generator is None and settings.api_key:
                        image_client = create_openai_compatible_client(
                            OpenAISettings(base_url=settings.base_url, api_key=settings.api_key,
                                           timeout_seconds=image_settings.timeout_seconds)
                        )
                        await stack.enter_async_context(image_client)
                        generator = OpenAISceneImageGenerator(image_client, instruction)
                    server.state.scene_image_instructions = instruction
                    server.state.game_sessions = MongoSessionStore(
                        database, scene_images_enabled=generator is not None, enable_progress_saves=True,
                        style_available=lambda style_id: instruction.style_for(style_id) is not None,
                    )
                    server.state.scene_images = SceneImageService(
                        SceneImageStore(database), generator, image_settings, instruction,
                    )
                turn = gm_transport
                opening = opening_transport
                summarize = stage_summary_transport
                epilogue = ending_epilogue_transport
                provider_timeout = settings.timeout_seconds
                if settings.api_key and any(transport is None for transport in (turn, opening, summarize, epilogue)):
                    http_client = create_openai_compatible_client(settings)
                    await stack.enter_async_context(http_client)
                    if turn is None:
                        turn = create_openai_compatible_transport(http_client, settings.model)
                    if opening is None:
                        opening = create_openai_compatible_transport(http_client, settings.model, opening=True)
                    if summarize is None:
                        summarize = create_openai_compatible_transport(
                            http_client, settings.model, response_model=StageSummaryOutput,
                        )
                    if epilogue is None:
                        epilogue = create_openai_compatible_transport(
                            http_client, settings.model, response_model=EndingDetail,
                        )
                server.state.stage_summarizer = StageSummarizer(
                    summarize, provider_timeout, EndingEpilogueGenerator(epilogue, provider_timeout),
                )
                server.state.gm_provider = (
                    OpenAICompatibleProvider(turn, provider_timeout) if turn is not None else None
                )
                server.state.opening_provider = (
                    OpenAICompatibleProvider(opening, provider_timeout) if opening is not None else None
                )
                if server.state.scene_images is not None:
                    workers = tuple(
                        asyncio.create_task(server.state.scene_images.run()) for _ in range(2)
                    )
                    workers += (asyncio.create_task(server.state.game_sessions.retry_ending_archives()),)
                try:
                    yield
                finally:
                    for worker in workers:
                        worker.cancel()
                    await asyncio.gather(*workers, return_exceptions=True)
        finally:
            if mongo_client is not None:
                await mongo_client.close()

    server = FastAPI(title="대체역사 시뮬레이터", lifespan=lifespan)
    server.add_api_route("/api/health", health, methods=["GET"])
    server.include_router(scene_image_router)
    server.include_router(resume_router)

    @server.post(
        "/api/game/start",
        response_model=StartResponse,
        responses={
            404: {"model": Error, "description": "지원되지 않는 챕터"},
            500: {"model": Error, "description": "유효하지 않은 챕터 화풍 설정"},
            503: {"model": Error, "description": "챕터 조회 실패"},
        },
        operation_id="startGame",
    )
    async def start_game(body: StartRequest, request: Request, response: Response) -> StartResponse:
        chapter = CHAPTERS.get(body.chapter_id)
        if chapter is None:
            raise HTTPException(status_code=404, detail="지원하지 않는 챕터입니다.")
        store: SessionStore | MongoSessionStore = request.app.state.game_sessions
        image_style_id = None
        if isinstance(store, MongoSessionStore) and store.scene_images_enabled:
            try:
                instruction = request.app.state.scene_image_instructions
                image_style_id = await resolve_start_image_style(
                    chapter.chapter_id, store.read_image_style,
                    lambda style_id: instruction.style_for(style_id) is not None,
                )
            except ChapterNotRegistered:
                raise HTTPException(status_code=404, detail="지원하지 않는 챕터입니다.") from None
            except ChapterImageStyleUnavailable:
                _LOGGER.warning("챕터 화풍 설정 오류 (%s)", chapter.chapter_id)
                raise HTTPException(
                    status_code=500, detail="챕터 이미지 설정을 사용할 수 없습니다.",
                ) from None
            except PyMongoError:
                _LOGGER.warning("챕터 설정 조회 실패 (%s)", chapter.chapter_id)
                raise HTTPException(
                    status_code=503, detail="챕터 설정을 일시적으로 조회할 수 없습니다.",
                ) from None
        opening_provider = request.app.state.opening_provider
        sources = await opening_sources(request.app.state.historical_sources, chapter.chapter_id) if opening_provider else ()
        opening = await get_opening(chapter, body.persona_input, opening_provider, sources)
        service: SceneImageService | None = request.app.state.scene_images
        guest = request.cookies.get(GUEST_COOKIE)
        owner_id = await service.store.find_guest(guest) if service else store.find_guest(guest)
        if owner_id is None:
            owner_id, token = await service.store.create_guest() if service else store.create_guest()
            response.set_cookie(
                GUEST_COOKIE, token, max_age=31536000, path="/", httponly=True,
                samesite="lax", secure=request.url.scheme == "https",
            )
        if isinstance(store, MongoSessionStore):
            session = await store.create(chapter, opening, user_id=owner_id, image_style_id=image_style_id)
        else:
            session = store.create(chapter, opening, user_id=owner_id)
        scene_image: SceneImageStatus = SceneImageFallback(entry_turn=1, reason="unavailable")
        if service is not None and owner_id is not None:
            key = SceneImageKeyDocument(session_id=session.session_id, entry_turn=1)
            scene_image = await _committed_image_status(service, owner_id, key) or scene_image
        opening_window = await turn_sources(
            request.app.state.historical_sources, chapter, session.turn, max_turn=session.max_turn,
        )
        return session.opening_response().model_copy(update={
            "source_progress": _source_progress(opening_window),
            "scene_entry_turn": 1, "scene_image": scene_image,
        })

    @server.post(
        "/api/game/save",
        response_model=ManualSaveResponse,
        responses={404: {"model": SaveNotFound}, 409: {"model": SaveConflict}, 503: {"model": SaveFailed}},
        operation_id="saveGame",
    )
    async def save_game(body: ManualSaveRequest, request: Request) -> ManualSaveResponse:
        store = request.app.state.game_sessions
        service = request.app.state.scene_images
        guest = request.cookies.get(GUEST_COOKIE)
        try:
            owner_id = await service.store.find_guest(guest) if service else store.find_guest(guest)
            if owner_id is None:
                raise SessionNotFound
            async with store.locked(
                body.session_id, owner_id=owner_id, enforce_owner=True, owned_only=True,
            ) as session:
                outcome = await save_confirmed_turn(store, owner_id, session, body.turn)
        except SessionNotFound:
            outcome = "session_not_found"
        except PyMongoError:
            outcome = "save_failed"
        if outcome == "saved":
            return ManualSaveResponse(session_id=body.session_id, turn=body.turn, save=ManualSaved())
        status = {
            "session_not_found": 404, "session_ended": 409,
            "turn_mismatch": 409, "save_superseded": 409,
        }.get(outcome, 503)
        _LOGGER.warning("수동 저장 실패 (%s)", outcome)
        raise HTTPException(status_code=status, detail=outcome if status != 503 else "save_failed")

    @server.post(
        "/api/game/turn",
        response_model=TurnResponse,
        responses={
            404: {"model": Error, "description": "존재하지 않는 세션"},
            409: {"model": Error, "description": "종료됐거나 요청 도중 변경된 회차"},
        },
        operation_id="playTurn",
    )
    async def play_turn(body: TurnRequest, request: Request) -> TurnResponse:
        store: SessionStore | MongoSessionStore = request.app.state.game_sessions
        service: SceneImageService | None = request.app.state.scene_images
        provider: GMProvider | None = request.app.state.gm_provider
        guest = request.cookies.get(GUEST_COOKIE)
        owner_id = await service.store.find_guest(guest) if service else store.find_guest(guest)
        locked = store.locked(body.session_id, owner_id=owner_id, enforce_owner=True)
        try:
            async with locked as session:
                session.require_active()
                source_store: HistoricalSourceStore | None = request.app.state.historical_sources
                previous_turn, previous_scene = session.turn, session.scene_id
                source_turn = session.turn
                if session.uses_revolution_pacing:
                    source_turn += 1
                source_window = await turn_sources(
                    source_store, session.chapter, source_turn, max_turn=session.max_turn,
                )
                opening_narrative = (
                    session.first_scene.narrative
                    if previous_turn == 1 and session.first_scene is not None else None
                )
                result = await get_gm_decision(
                    GMTurnContext(
                        chapter_id=session.chapter.chapter_id,
                        turn=session.turn,
                        result_turn=session.turn + 1,
                        max_turn=session.max_turn,
                        current_trust=session.current_trust,
                        persona=session.persona,
                        stats=session.stats,
                        scene_id=session.scene_id,
                        recent_history=tuple(session.recent_history),
                        player_input=body.player_input,
                        historical_sources=source_window.sources,
                        focus_source=source_window.focus,
                        opening_narrative=opening_narrative,
                    ),
                    provider,
                )
                focus = source_window.focus
                summarizer: StageSummarizer = request.app.state.stage_summarizer
                result_response = await summarizer.apply_turn(
                    session, body.player_input, result.decision, is_fallback=result.is_fallback,
                    narrative_stage=source_stage(focus) if focus is not None else None,
                    source_window=source_window,
                )
                entry = session.scene_entry_turn
                ending_detail = session.ending_detail
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="게임 세션을 찾을 수 없습니다.") from None
        except SessionEnded:
            raise HTTPException(status_code=409, detail="이미 종료된 게임 세션입니다.") from None
        except TurnRewound:
            raise HTTPException(status_code=409, detail="회차가 변경되었습니다. 다시 불러와 주세요.") from None
        save_result_code = await after_turn_confirmed(
            store, owner_id, session, previous_turn, previous_scene,
            partial(read_turn_part_order, source_store, revolution_pacing=session.uses_revolution_pacing),
        )
        save_response = _TURN_SAVE_RESPONSES[save_result_code]
        if save_response.status == "failed":
            _LOGGER.warning("확정 턴 저장 실패 (%s, %s, %s)", session.turn, save_response.operation, save_response.stage)
        result = TurnResponse(
            **result_response.model_dump(), save=save_response, ending_detail=ending_detail,
        )
        source_progress = _source_progress(source_window)
        scene_image: SceneImageStatus = SceneImageFallback(entry_turn=entry, reason="unavailable")
        if service is not None:
            if owner_id is None:
                return result.model_copy(update={"source_progress": source_progress})
            key = SceneImageKeyDocument(session_id=body.session_id, entry_turn=entry)
            scene_image = await _committed_image_status(service, owner_id, key) or scene_image
        return result.model_copy(update={
            "source_progress": source_progress,
            "scene_entry_turn": entry, "scene_image": scene_image,
            "ending_scene_entry_turn": entry if result_response.ending is not None else None,
        })

    return server


app = create_app()
