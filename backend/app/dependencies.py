"""Reusable FastAPI dependencies for DB sessions, state store, and JWT auth."""

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.services.indexing_queue import (
    BackgroundTasksIndexingJobDispatcher,
    IndexingJobDispatcher,
)
from app.services.security import (
    TokenValidationError,
    decode_access_token_payload,
)
from app.services.state_store import StateStore
from app.services.token_blacklist import is_access_token_revoked
from app.services.user_service import get_user_by_id
from db.models import User
from db.session import AsyncSessionLocal, get_session
from rag_bridge import RAGWebSocketBridge

_bearer_scheme = HTTPBearer(auto_error=False)
_default_indexing_dispatcher = BackgroundTasksIndexingJobDispatcher()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async SQLAlchemy session using ``db.session.get_session``."""
    async for session in get_session():
        yield session


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the async session factory for background tasks."""
    return AsyncSessionLocal


def get_app_settings() -> Settings:
    """Return current application settings."""
    return get_settings()


def get_state_store(request: Request) -> StateStore:
    """Retrieve the shared Redis/in-memory state store from ``app.state``."""
    return request.app.state.state_store


def get_rag_bridge(request: Request) -> RAGWebSocketBridge:
    """Retrieve the shared RAG WebSocket bridge from ``app.state``."""
    return request.app.state.rag_bridge


def get_indexing_dispatcher(request: Request) -> IndexingJobDispatcher:
    """Retrieve the configured indexing job dispatcher from ``app.state``.

    Args:
        request: Incoming FastAPI request.

    Returns:
        The application's :class:`~app.services.indexing_queue.IndexingJobDispatcher`.
    """
    dispatcher = getattr(request.app.state, "indexing_dispatcher", None)
    if dispatcher is None:
        return _default_indexing_dispatcher
    return dispatcher


async def get_current_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    state_store: Annotated[StateStore, Depends(get_state_store)],
) -> User:
    """Authenticate the request via Bearer JWT header or ``access_token`` cookie.

    Args:
        request: Incoming FastAPI request.
        credentials: Optional HTTP Bearer authorization credentials.
        session: Active async database session.
        settings: Application settings.
        state_store: Shared state store holding blacklisted token markers.

    Returns:
        Active :class:`~db.models.User` corresponding to the validated JWT.

    Raises:
        HTTPException: 401 if token is missing/invalid/expired/revoked or user is
            inactive.
    """
    token = (
        credentials.credentials if credentials else request.cookies.get("access_token")
    )
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        decoded = decode_access_token_payload(token, settings)
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if await is_access_token_revoked(
        state_store,
        token,
        settings,
        decoded=decoded,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await get_user_by_id(session, decoded.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive user account",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
