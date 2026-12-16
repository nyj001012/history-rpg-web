import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from pymongo.errors import PyMongoError

from .application.gm_turn import GMProvider, GMTurnContext, get_gm_decision
from .application.opening import get_opening
from .application.scene_image_service import SceneImageService
from .config import GeminiSettings, LLMSettings, MongoSettings, SceneImageSettings
from .domain.chapter.constants import CHAPTERS
from .domain.documents.scene_images import SceneImageKeyDocument
from .domain.session.exceptions import SessionEnded, SessionNotFound
from .domain.session.scene_images import SceneImageGenerator
from .infrastructure.gemini import (
    GMTransport,
    GeminiProvider,
    create_gemini_client,
    create_gemini_transport,
)
from .infrastructure.openai_compatible import (
    OpenAICompatibleProvider,
    create_openai_compatible_client,
    create_openai_compatible_transport,
)
from .infrastructure.historical_source_store import HistoricalSourceStore
from .infrastructure.gemini_images import (
    GeminiSceneImageGenerator,
    create_image_client,
    load_scene_instruction,
)
from .infrastructure.mongo_session_store import MongoSessionStore
from .infrastructure.mongodb import create_mongo_client, get_database
from .infrastructure.mongodb_indexes import ensure_indexes
from .infrastructure.session_store import SessionStore
from .infrastructure.scene_image_store import SceneImageStore
from .logger import configure_logging
from .scene_image_routes import GUEST_COOKIE, router as scene_image_router
from .schemas.requests import StartRequest, TurnRequest
from .schemas.responses import Error, StartResponse, TurnResponse
from .schemas.scene_images import SceneImageFallback, SceneImageStatus


_LOGGER = logging.getLogger(__name__)


def health() -> dict[str, str]:
    return {"status": "ok"}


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
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(server: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        settings = GeminiSettings.from_environment()
        llm_settings = LLMSettings.from_environment()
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
                    instruction, prompt_version = load_scene_instruction()
                    generator = scene_image_generator
                    if generator is None and settings.api_key:
                        image_client = create_image_client(settings.api_key, image_settings.timeout_seconds)
                        stack.callback(image_client.close)
                        await stack.enter_async_context(image_client.aio)
                        generator = GeminiSceneImageGenerator(image_client, instruction)
                    server.state.game_sessions = MongoSessionStore(
                        database, scene_images_enabled=generator is not None,
                    )
                    server.state.scene_images = SceneImageService(
                        SceneImageStore(database), generator, image_settings, prompt_version,
                    )
                turn = gm_transport
                opening = opening_transport
                use_openai_compatible = llm_settings.provider == "openai_compatible"
                provider_timeout = (
                    llm_settings.timeout_seconds
                    if use_openai_compatible
                    else settings.timeout_seconds
                )

                if use_openai_compatible:
                    if llm_settings.api_key and (turn is None or opening is None):
                        http_client = create_openai_compatible_client(llm_settings)
                        await stack.enter_async_context(http_client)
                        if turn is None:
                            turn = create_openai_compatible_transport(
                                http_client, llm_settings.model
                            )
                        if opening is None:
                            opening = create_openai_compatible_transport(
                                http_client, llm_settings.model, opening=True
                            )
                    server.state.gm_provider = (
                        OpenAICompatibleProvider(turn, provider_timeout)
                        if turn is not None
                        else None
                    )
                    server.state.opening_provider = (
                        OpenAICompatibleProvider(opening, provider_timeout)
                        if opening is not None
                        else None
                    )
                else:
                    if settings.api_key and (turn is None or opening is None):
                        client = create_gemini_client(settings)
                        stack.callback(client.close)
                        await stack.enter_async_context(client.aio)
                        if turn is None:
                            turn = create_gemini_transport(
                                client, settings.model, thinking_budget=settings.thinking_budget
                            )
                        if opening is None:
                            opening = create_gemini_transport(
                                client,
                                settings.model,
                                opening=True,
                                thinking_budget=settings.thinking_budget,
                            )

                    server.state.gm_provider = (
                        GeminiProvider(turn, provider_timeout) if turn is not None else None
                    )
                    server.state.opening_provider = (
                        GeminiProvider(opening, provider_timeout)
                        if opening is not None
                        else None
                    )
                if server.state.scene_images is not None:
                    workers = tuple(
                        asyncio.create_task(server.state.scene_images.run()) for _ in range(2)
                    )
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

    @server.post(
        "/api/game/start",
        response_model=StartResponse,
        responses={404: {"model": Error, "description": "지원되지 않는 챕터"}},
        operation_id="startGame",
    )
    async def start_game(body: StartRequest, request: Request, response: Response) -> StartResponse:
        chapter = CHAPTERS.get(body.chapter_id)
        if chapter is None:
            raise HTTPException(status_code=404, detail="지원하지 않는 챕터입니다.")
        store: SessionStore | MongoSessionStore = request.app.state.game_sessions
        opening = await get_opening(
            chapter, body.persona_input, request.app.state.opening_provider
        )
        service: SceneImageService | None = request.app.state.scene_images
        owner_id = None
        if isinstance(store, MongoSessionStore):
            assert service is not None
            owner_id = await service.store.find_guest(request.cookies.get(GUEST_COOKIE))
            if owner_id is None:
                owner_id, token = await service.store.create_guest()
                response.set_cookie(
                    GUEST_COOKIE, token, max_age=31536000, path="/", httponly=True,
                    samesite="lax", secure=request.url.scheme == "https",
                )
            session = await store.create(chapter, opening, user_id=owner_id)
        else:
            session = store.create(chapter, opening)
        scene_image: SceneImageStatus = SceneImageFallback(entry_turn=1, reason="unavailable")
        if service is not None and owner_id is not None:
            key = SceneImageKeyDocument(session_id=session.session_id, entry_turn=1)
            scene_image = await _committed_image_status(service, owner_id, key) or scene_image
        return session.opening_response().model_copy(update={
            "scene_entry_turn": 1, "scene_image": scene_image,
        })

    @server.post(
        "/api/game/turn",
        response_model=TurnResponse,
        responses={
            404: {"model": Error, "description": "존재하지 않는 세션"},
            409: {"model": Error, "description": "이미 종료된 세션"},
        },
        operation_id="playTurn",
    )
    async def play_turn(body: TurnRequest, request: Request) -> TurnResponse:
        store: SessionStore | MongoSessionStore = request.app.state.game_sessions
        service: SceneImageService | None = request.app.state.scene_images
        provider: GMProvider | None = request.app.state.gm_provider
        owner_id = await service.store.find_guest(request.cookies.get(GUEST_COOKIE)) if service else None
        locked = (
            store.locked(body.session_id, owner_id=owner_id, enforce_owner=True)
            if isinstance(store, MongoSessionStore) else store.locked(body.session_id)
        )
        try:
            async with locked as session:
                session.require_active()
                source_store: HistoricalSourceStore | None = request.app.state.historical_sources
                sources = ()
                if source_store is not None:
                    try:
                        sources = await source_store.find_for_turn(
                            session.chapter.chapter_id, session.turn, session.chapter.max_turn
                        )
                    except Exception as error:
                        _LOGGER.warning("역사 사료 조회 실패 (%s)", type(error).__name__)
                result = await get_gm_decision(
                    GMTurnContext(
                        chapter_id=session.chapter.chapter_id,
                        turn=session.turn,
                        current_trust=session.current_trust,
                        persona=session.persona,
                        stats=session.stats,
                        scene_id=session.scene_id,
                        recent_history=tuple(session.recent_history),
                        player_input=body.player_input,
                        historical_sources=sources,
                    ),
                    provider,
                )
                result_response = session.apply_decision(
                    body.player_input, result.decision, is_fallback=result.is_fallback
                )
                entry = session.scene_entry_turn
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="게임 세션을 찾을 수 없습니다.") from None
        except SessionEnded:
            raise HTTPException(status_code=409, detail="이미 종료된 게임 세션입니다.") from None
        if service is not None:
            if owner_id is None:
                return result_response
            key = SceneImageKeyDocument(session_id=body.session_id, entry_turn=entry)
            committed_image = await _committed_image_status(service, owner_id, key)
            if committed_image is None:
                return result_response
            scene_image = committed_image
        else:
            scene_image = SceneImageFallback(entry_turn=entry, reason="unavailable")
        return result_response.model_copy(update={
            "scene_entry_turn": entry, "scene_image": scene_image,
            "ending_scene_entry_turn": entry if result_response.ending is not None else None,
        })

    return server


app = create_app()
