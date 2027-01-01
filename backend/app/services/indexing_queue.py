"""Persistent job tracking and FastAPI background dispatch for indexing work.

Every ingestion or vector-indexing operation creates an :class:`IndexingJob`
row before work is scheduled. The HTTP request returns a job id immediately
while a ``FastAPI`` background task advances the persisted status through
``pending`` -> ``indexing`` -> ``ready`` or ``failed``. Clients poll the job
endpoints to observe progress and results.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import BackgroundTasks
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import IndexingJob, IndexingJobStatus, IndexingJobType

logger = logging.getLogger(__name__)

JobHandler = Callable[[], Awaitable[dict[str, Any] | None]]


class IndexingJobNotFoundError(Exception):
    """Raised when an indexing job is missing or owned by another user."""


def _utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _format_error(exc: Exception) -> str:
    """Build a bounded, human-readable failure message from an exception."""
    detail = str(exc).strip()
    message = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    return message[:2000]


async def create_indexing_job(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    job_type: IndexingJobType,
    platform: str | None = None,
    items_total: int = 0,
) -> IndexingJob:
    """Persist a new ``pending`` indexing job.

    Args:
        session: Active async database session.
        user_id: UUID of the user who initiated the job.
        persona_id: UUID of the target persona.
        job_type: Kind of ingestion or indexing work to perform.
        platform: Optional source platform label.
        items_total: Number of queued source items reported to the client.

    Returns:
        The committed :class:`~db.models.IndexingJob` in ``pending`` state.
    """
    job = IndexingJob(
        user_id=user_id,
        persona_id=persona_id,
        job_type=job_type,
        status=IndexingJobStatus.pending,
        platform=platform,
        items_total=items_total,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job


async def get_indexing_job(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    job_id: uuid.UUID,
) -> IndexingJob:
    """Fetch a single job owned by *user_id*.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        job_id: UUID of the job to fetch.

    Returns:
        Matching :class:`~db.models.IndexingJob`.

    Raises:
        IndexingJobNotFoundError: If the job does not exist or belongs to
            another user.
    """
    job = await session.scalar(
        select(IndexingJob).where(
            IndexingJob.id == job_id,
            IndexingJob.user_id == user_id,
        )
    )
    if job is None:
        raise IndexingJobNotFoundError(f"Indexing job {job_id} was not found")
    return job


async def list_indexing_jobs(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    persona_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[IndexingJob]:
    """List indexing jobs owned by *user_id*, newest first.

    Args:
        session: Active async database session.
        user_id: UUID of the requesting owner.
        persona_id: Optional persona filter.
        limit: Maximum number of jobs to return.

    Returns:
        Jobs owned by the user, ordered newest first.
    """
    stmt = select(IndexingJob).where(IndexingJob.user_id == user_id)
    if persona_id is not None:
        stmt = stmt.where(IndexingJob.persona_id == persona_id)
    stmt = stmt.order_by(IndexingJob.created_at.desc()).limit(limit)
    return list((await session.scalars(stmt)).all())


async def run_indexing_job(
    *,
    job_id: uuid.UUID,
    handler: JobHandler,
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any] | None:
    """Execute a queued job and persist its ``indexing``/terminal statuses.

    Args:
        job_id: UUID of the persisted :class:`~db.models.IndexingJob`.
        handler: Awaitable callable that performs the ingestion or indexing
            work and returns a JSON-serializable summary dictionary.
        session_factory: Async session factory used for status updates.

    Returns:
        The handler result on success, or ``None`` when the job fails or no
        longer exists.
    """
    async with session_factory() as session:
        job = await session.get(IndexingJob, job_id)
        if job is None:
            logger.warning("Indexing job %s no longer exists; skipping", job_id)
            return None
        job.status = IndexingJobStatus.indexing
        job.started_at = _utcnow()
        job.error = None
        await session.commit()

    try:
        result = await handler()
    except Exception as exc:
        logger.exception("Indexing job %s failed", job_id)
        async with session_factory() as session:
            job = await session.get(IndexingJob, job_id)
            if job is not None:
                job.status = IndexingJobStatus.failed
                job.error = _format_error(exc)
                job.completed_at = _utcnow()
                await session.commit()
        return None

    encoded_result = jsonable_encoder(result) if result is not None else None
    async with session_factory() as session:
        job = await session.get(IndexingJob, job_id)
        if job is None:
            logger.warning("Indexing job %s was deleted before completion", job_id)
            return result
        job.status = IndexingJobStatus.ready
        job.error = None
        job.result = encoded_result
        job.completed_at = _utcnow()
        await session.commit()
    return result


class IndexingJobDispatcher:
    """Interface for scheduling an indexing job after the HTTP response."""

    def dispatch(
        self,
        background_tasks: BackgroundTasks,
        *,
        job_id: uuid.UUID,
        handler: JobHandler,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """Schedule *handler* to run for *job_id*.

        Args:
            background_tasks: FastAPI background task collector for the request.
            job_id: UUID of the persisted job.
            handler: Awaitable work callable.
            session_factory: Async session factory for worker status updates.

        Raises:
            NotImplementedError: Always, unless overridden by a subclass.
        """
        raise NotImplementedError


class BackgroundTasksIndexingJobDispatcher(IndexingJobDispatcher):
    """Dispatcher backed by FastAPI's per-response ``BackgroundTasks``."""

    def dispatch(
        self,
        background_tasks: BackgroundTasks,
        *,
        job_id: uuid.UUID,
        handler: JobHandler,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """Queue :func:`run_indexing_job` to execute after the response is sent.

        Args:
            background_tasks: FastAPI background task collector for the request.
            job_id: UUID of the persisted job.
            handler: Awaitable work callable.
            session_factory: Async session factory for worker status updates.
        """
        background_tasks.add_task(
            run_indexing_job,
            job_id=job_id,
            handler=handler,
            session_factory=session_factory,
        )
