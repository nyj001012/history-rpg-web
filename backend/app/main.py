import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from .application.gm_turn import GMProvider, GMTurnContext, get_gm_decision
from .application.opening import get_opening
from .config import GeminiSettings, LLMSettings, MongoSettings
from .domain.chapter.constants import CHAPTERS
from .domain.session.exceptions import SessionEnded, SessionNotFound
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
from .infrastructure.mongo_session_store import MongoSessionStore
from .infrastructure.mongodb import create_mongo_client, get_database
from .infrastructure.mongodb_indexes import ensure_indexes
from .infrastructure.session_store import SessionStore
from .logger import configure_logging
from .schemas.requests import StartRequest, TurnRequest
from .schemas.responses import Error, StartResponse, TurnResponse


_LOGGER = logging.getLogger(__name__)


def health() -> dict[str, str]:
    return {"status": "ok"}


def create_app(
    gm_transport: GMTransport | None = None, opening_transport: GMTransport | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(server: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        settings = GeminiSettings.from_environment()
        llm_settings = LLMSettings.from_environment()
        mongo_settings = MongoSettings.from_environment()
        mongo_client = create_mongo_client(mongo_settings) if mongo_settings.uri else None
        try:
            if mongo_client is None:
                server.state.game_sessions = SessionStore()
                server.state.historical_sources = None
            else:
                database = get_database(mongo_client, mongo_settings)
                await ensure_indexes(database)
                server.state.game_sessions = MongoSessionStore(database)
                server.state.historical_sources = HistoricalSourceStore(database)

            async with AsyncExitStack() as stack:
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
                yield
        finally:
            if mongo_client is not None:
                await mongo_client.close()

    server = FastAPI(title="대체역사 시뮬레이터", lifespan=lifespan)
    server.add_api_route("/api/health", health, methods=["GET"])

    @server.post(
        "/api/game/start",
        response_model=StartResponse,
        responses={404: {"model": Error, "description": "지원되지 않는 챕터"}},
        operation_id="startGame",
    )
    async def start_game(body: StartRequest, request: Request) -> StartResponse:
        chapter = CHAPTERS.get(body.chapter_id)
        if chapter is None:
            raise HTTPException(status_code=404, detail="지원하지 않는 챕터입니다.")
        store: SessionStore | MongoSessionStore = request.app.state.game_sessions
        opening = await get_opening(
            chapter, body.persona_input, request.app.state.opening_provider
        )
        if isinstance(store, MongoSessionStore):
            session = await store.create(chapter, opening)
        else:
            session = store.create(chapter, opening)
        return session.opening_response()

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
        provider: GMProvider | None = request.app.state.gm_provider
        try:
            async with store.locked(body.session_id) as session:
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
                return session.apply_decision(
                    body.player_input, result.decision, is_fallback=result.is_fallback
                )
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="게임 세션을 찾을 수 없습니다.") from None
        except SessionEnded:
            raise HTTPException(status_code=409, detail="이미 종료된 게임 세션입니다.") from None

    return server


app = create_app()
