"""FastAPI application entry point and router registration for Kifi."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.dependencies import get_session_factory
from app.routers import agents, auth, health, integrations, personas, webhooks
from app.services.indexing_queue import (
    BackgroundTasksIndexingJobDispatcher,
    IndexingJobDispatcher,
)
from app.services.state_store import (
    RedisStateStore,
    StateStore,
    create_state_store,
    resolve_reachable_state_store,
)
from app.services.webhook_runtime import WebhookRuntime, build_webhook_runtime
from db.session import engine
from rag_bridge import (
    RAGBridgeConfigError,
    RAGBridgeConnectionError,
    RAGWebSocketBridge,
)

logger = logging.getLogger(__name__)


def _cors_origins() -> list[str]:
    """Build deduplicated HTTP(S) CORS origins from environment settings."""
    settings = get_settings()
    origins: list[str] = []
    for raw in (settings.frontend_url, *settings.allowed_redirect_urls):
        parsed = urlparse(raw)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}".lower()
            if origin not in origins:
                origins.append(origin)
    return origins or ["http://localhost:3000"]


def create_app(
    state_store: StateStore | None = None,
    rag_bridge: RAGWebSocketBridge | None = None,
    indexing_dispatcher: IndexingJobDispatcher | None = None,
    webhook_runtime: WebhookRuntime | None = None,
) -> FastAPI:
    """Create and configure the Kifi FastAPI application.

    Args:
        state_store: Optional custom state store (useful for injecting an
            in-memory store in unit tests).
        rag_bridge: Optional custom :class:`~rag_bridge.RAGWebSocketBridge`
            instance (useful for injecting a test bridge).
        indexing_dispatcher: Optional custom indexing job dispatcher. Defaults
            to FastAPI ``BackgroundTasks`` execution.
        webhook_runtime: Optional custom :class:`~app.services.webhook_runtime.WebhookRuntime`
            instance (useful for injecting test doubles).

    Returns:
        Configured :class:`fastapi.FastAPI` instance.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        owns_store = state_store is None
        owns_bridge = rag_bridge is None
        owns_webhook_runtime = (
            webhook_runtime is None
            and getattr(application.state, "webhook_runtime", None) is None
        )
        if getattr(application.state, "state_store", None) is None:
            candidate_store = create_state_store(
                redis_url=settings.redis_url,
                use_in_memory=settings.use_in_memory_state_store,
                require_redis=settings.require_redis,
            )
            application.state.state_store = await resolve_reachable_state_store(
                candidate_store,
                require_redis=settings.require_redis,
            )
        if owns_bridge and not application.state.rag_bridge.is_connected:
            try:
                await application.state.rag_bridge.connect()
            except (RAGBridgeConfigError, RAGBridgeConnectionError) as exc:
                logger.warning(
                    "RAG WebSocket bridge did not connect on startup: %s", exc
                )
        if owns_webhook_runtime:
            session_factory = getattr(application.state, "session_factory", None)
            if session_factory is None:
                factory_dep = application.dependency_overrides.get(
                    get_session_factory, get_session_factory
                )
                session_factory = factory_dep()
            application.state.webhook_runtime = build_webhook_runtime(
                session_factory=session_factory,
                rag_bridge=application.state.rag_bridge,
                settings=settings,
                redis_enabled=isinstance(
                    application.state.state_store, RedisStateStore
                ),
            )
        try:
            yield
        finally:
            if (
                owns_webhook_runtime
                and getattr(application.state, "webhook_runtime", None) is not None
            ):
                await application.state.webhook_runtime.close()
            if (
                owns_bridge
                and getattr(application.state, "rag_bridge", None) is not None
            ):
                await application.state.rag_bridge.disconnect()
            if (
                owns_store
                and getattr(application.state, "state_store", None) is not None
            ):
                await application.state.state_store.close()
            await engine.dispose()

    application = FastAPI(
        title="Kifi Backend API",
        version="0.1.0",
        description="Minimal FastAPI backend skeleton for Kifi.",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if state_store is not None:
        application.state.state_store = state_store
    if webhook_runtime is not None:
        application.state.webhook_runtime = webhook_runtime
    application.state.rag_bridge = (
        rag_bridge if rag_bridge is not None else RAGWebSocketBridge()
    )
    application.state.indexing_dispatcher = (
        indexing_dispatcher
        if indexing_dispatcher is not None
        else BackgroundTasksIndexingJobDispatcher()
    )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )

    application.include_router(health.router)
    application.include_router(auth.router)
    application.include_router(personas.router)
    application.include_router(integrations.router)
    application.include_router(agents.router)
    application.include_router(webhooks.router)
    return application


app = create_app()
