"""Health check endpoint verifying API, database, and Redis readiness."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db, get_state_store
from app.services.state_store import StateStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    store: Annotated[StateStore, Depends(get_state_store)],
) -> dict[str, str]:
    """Verify that the application, database, and Redis store are reachable."""
    db_status = "ok"
    redis_status = "ok"

    try:
        await session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Database health check failed")
        db_status = "error"

    try:
        if not await store.ping():
            redis_status = "error"
    except Exception:
        logger.exception("Redis health check failed")
        redis_status = "error"

    overall = "ok" if db_status == "ok" and redis_status == "ok" else "degraded"
    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": overall,
        "database": db_status,
        "redis": redis_status,
    }
