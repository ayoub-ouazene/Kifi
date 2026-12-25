"""Developer API routes for agent inference (``POST /api/v1/agents/{persona_id}/generate-reply``)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.dependencies import (
    get_app_settings,
    get_db,
    get_rag_bridge,
    get_state_store,
)
from app.schemas.agents import GenerateReplyRequest, GenerateReplyResponse
from app.services.developer_inference import (
    AgentAuthError,
    AgentForbiddenError,
    AgentNotFoundError,
    AgentNotReadyError,
    AgentQuotaExceededError,
    AgentTimeoutError,
    AgentUnavailableError,
    AgentUpstreamError,
    authorize_persona_access,
    generate_agent_reply,
)
from app.services.state_store import StateStore
from rag_bridge import RAGWebSocketBridge

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_bearer_scheme = HTTPBearer(auto_error=False)


def _map_inference_exception(exc: Exception) -> HTTPException:
    """Translate developer inference service exceptions into HTTP exceptions."""
    if isinstance(exc, AgentAuthError):
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )
    if isinstance(exc, AgentForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, AgentNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, AgentNotReadyError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, AgentQuotaExceededError):
        return HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)
        )
    if isinstance(exc, AgentTimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        )
    if isinstance(exc, AgentUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RAG inference service is currently unavailable",
        )
    if isinstance(exc, AgentUpstreamError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    raise exc


@router.post(
    "/{persona_id}/generate-reply",
    response_model=GenerateReplyResponse,
)
async def generate_reply(
    persona_id: uuid.UUID,
    payload: GenerateReplyRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    bridge: Annotated[RAGWebSocketBridge, Depends(get_rag_bridge)],
    state_store: Annotated[StateStore, Depends(get_state_store)],
    api_key: Annotated[str | None, Security(_api_key_header)] = None,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ] = None,
) -> GenerateReplyResponse:
    """Validate incoming message(s), run RAG inference via WS bridge, and return reply bursts."""
    jwt_token = (
        credentials.credentials if credentials else request.cookies.get("access_token")
    )

    try:
        persona = await authorize_persona_access(
            session=session,
            persona_id=persona_id,
            settings=settings,
            api_key=api_key,
            jwt_token=jwt_token,
            state_store=state_store,
        )
        return await generate_agent_reply(
            persona=persona,
            payload=payload,
            bridge=bridge,
        )
    except (
        AgentAuthError,
        AgentForbiddenError,
        AgentNotFoundError,
        AgentNotReadyError,
        AgentQuotaExceededError,
        AgentTimeoutError,
        AgentUnavailableError,
        AgentUpstreamError,
    ) as exc:
        raise _map_inference_exception(exc) from exc
