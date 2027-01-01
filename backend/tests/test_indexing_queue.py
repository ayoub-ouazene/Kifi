"""Tests for the asynchronous indexing job queue and status endpoints."""

import io
import json
import uuid
import zipfile

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.services import ingestion_bridge
from app.services.indexing_queue import (
    IndexingJobDispatcher,
    IndexingJobNotFoundError,
    create_indexing_job,
    get_indexing_job,
    list_indexing_jobs,
    run_indexing_job,
)
from db.models import (
    AuthProvider,
    Base,
    IndexingJobStatus,
    IndexingJobType,
    Persona,
    User,
)


@pytest_asyncio.fixture
async def queue_session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


async def _seed_user_and_persona(session_factory) -> tuple[uuid.UUID, uuid.UUID]:
    async with session_factory() as session:
        user = User(
            email=f"{uuid.uuid4().hex[:8]}@example.com",
            auth_provider=AuthProvider.local,
        )
        session.add(user)
        await session.flush()
        persona = Persona(user_id=user.id, name=f"Persona-{uuid.uuid4().hex[:6]}")
        session.add(persona)
        await session.commit()
        return user.id, persona.id


class _RecordingDispatcher(IndexingJobDispatcher):
    """Test dispatcher that captures jobs instead of running them inline."""

    def __init__(self) -> None:
        self.jobs: list[tuple[uuid.UUID, object, object]] = []

    def dispatch(
        self,
        background_tasks,
        *,
        job_id,
        handler,
        session_factory,
    ) -> None:
        """Store the scheduled job for explicit execution by the test."""
        self.jobs.append((job_id, handler, session_factory))


async def _register_user(client, email: str) -> tuple[dict[str, str], uuid.UUID]:
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['access_token']}"},
        uuid.UUID(data["user"]["id"]),
    )


async def _create_persona(
    session_factory,
    user_id: uuid.UUID,
) -> uuid.UUID:
    async with session_factory() as session:
        persona = Persona(user_id=user_id, name=f"Queue-{uuid.uuid4().hex[:6]}")
        session.add(persona)
        await session.commit()
        return persona.id


def _make_valid_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        payload = {
            "title": "Friend",
            "participants": [{"name": "Me"}, {"name": "Friend"}],
            "messages": [
                {
                    "sender_name": "Me" if i % 2 == 0 else "Friend",
                    "timestamp_ms": 1700000000000 + i * 180000,
                    "content": f"Message {i}",
                }
                for i in range(105)
            ],
        }
        zf.writestr(
            "messages/inbox/thread_keep/message_1.json",
            json.dumps(payload),
        )
    return buf.getvalue()


@pytest.mark.asyncio
async def test_job_transitions_pending_to_indexing_to_ready(queue_session_factory):
    session_factory = queue_session_factory
    user_id, persona_id = await _seed_user_and_persona(session_factory)

    async with session_factory() as session:
        job = await create_indexing_job(
            session,
            user_id=user_id,
            persona_id=persona_id,
            job_type=IndexingJobType.ingest_zip,
            platform="zip",
            items_total=2,
        )
        job_id = job.id
        assert job.status is IndexingJobStatus.pending
        assert job.started_at is None

    observed_statuses: list[IndexingJobStatus] = []

    async def handler() -> dict[str, int]:
        async with session_factory() as session:
            current = await get_indexing_job(
                session,
                user_id=user_id,
                job_id=job_id,
            )
            observed_statuses.append(current.status)
            assert current.started_at is not None
        return {"messages_saved": 42}

    result = await run_indexing_job(
        job_id=job_id,
        handler=handler,
        session_factory=session_factory,
    )
    assert result == {"messages_saved": 42}
    assert observed_statuses == [IndexingJobStatus.indexing]

    async with session_factory() as session:
        completed = await get_indexing_job(
            session,
            user_id=user_id,
            job_id=job_id,
        )
        assert completed.status is IndexingJobStatus.ready
        assert completed.result == {"messages_saved": 42}
        assert completed.error is None
        assert completed.started_at is not None
        assert completed.completed_at is not None


@pytest.mark.asyncio
async def test_job_failure_records_failed_status_and_error(queue_session_factory):
    session_factory = queue_session_factory
    user_id, persona_id = await _seed_user_and_persona(session_factory)

    async with session_factory() as session:
        job = await create_indexing_job(
            session,
            user_id=user_id,
            persona_id=persona_id,
            job_type=IndexingJobType.index_rag,
        )
        job_id = job.id

    async def failing_handler() -> dict[str, int]:
        raise ValueError("vector store unavailable")

    result = await run_indexing_job(
        job_id=job_id,
        handler=failing_handler,
        session_factory=session_factory,
    )
    assert result is None

    async with session_factory() as session:
        failed = await get_indexing_job(
            session,
            user_id=user_id,
            job_id=job_id,
        )
        assert failed.status is IndexingJobStatus.failed
        assert failed.result is None
        assert failed.error is not None
        assert "ValueError: vector store unavailable" in failed.error
        assert failed.completed_at is not None


@pytest.mark.asyncio
async def test_job_helpers_enforce_ownership_and_missing_jobs(queue_session_factory):
    session_factory = queue_session_factory
    user_id, persona_id = await _seed_user_and_persona(session_factory)
    other_user_id, _ = await _seed_user_and_persona(session_factory)

    async with session_factory() as session:
        job = await create_indexing_job(
            session,
            user_id=user_id,
            persona_id=persona_id,
            job_type=IndexingJobType.index_rag,
        )
        job_id = job.id

        with pytest.raises(IndexingJobNotFoundError):
            await get_indexing_job(
                session,
                user_id=other_user_id,
                job_id=job_id,
            )

        jobs = await list_indexing_jobs(session, user_id=user_id)
        assert [item.id for item in jobs] == [job_id]
        assert await list_indexing_jobs(session, user_id=other_user_id) == []

    async def handler() -> dict[str, int]:
        return {"ok": 1}

    missing = await run_indexing_job(
        job_id=uuid.uuid4(),
        handler=handler,
        session_factory=session_factory,
    )
    assert missing is None


@pytest.mark.asyncio
async def test_zip_upload_returns_before_worker_and_polls_to_ready(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    dispatcher = _RecordingDispatcher()
    api_ctx["app"].state.indexing_dispatcher = dispatcher

    headers, user_id = await _register_user(client, "queue-zip@example.com")
    persona_id = await _create_persona(session_factory, user_id)

    upload_resp = await client.post(
        "/api/v1/integrations/zip/upload",
        headers=headers,
        data={"persona_id": str(persona_id), "owner_name": "Me"},
        files={
            "file": (
                "export.zip",
                _make_valid_zip_bytes(),
                "application/zip",
            )
        },
    )
    assert upload_resp.status_code == 202
    queued = upload_resp.json()
    assert queued["status"] == "pending"
    assert queued["job_type"] == "ingest_zip"
    assert queued["items_queued"] == 1
    assert len(dispatcher.jobs) == 1
    assert dispatcher.jobs[0][0] == uuid.UUID(queued["job_id"])

    pending_resp = await client.get(
        f"/api/v1/integrations/jobs/{queued['job_id']}",
        headers=headers,
    )
    assert pending_resp.status_code == 200
    assert pending_resp.json()["status"] == "pending"
    assert pending_resp.json()["result"] is None

    job_id, handler, worker_session_factory = dispatcher.jobs[0]
    await run_indexing_job(
        job_id=job_id,
        handler=handler,
        session_factory=worker_session_factory,
    )

    ready_resp = await client.get(
        f"/api/v1/integrations/jobs/{job_id}",
        headers=headers,
    )
    assert ready_resp.status_code == 200
    ready = ready_resp.json()
    assert ready["status"] == "ready"
    assert ready["result"]["conversations_saved"] == 1
    assert ready["result"]["messages_saved"] == 105
    assert ready["started_at"] is not None
    assert ready["completed_at"] is not None

    list_resp = await client.get(
        "/api/v1/integrations/jobs",
        headers=headers,
        params={"persona_id": str(persona_id)},
    )
    assert list_resp.status_code == 200
    assert [item["id"] for item in list_resp.json()] == [queued["job_id"]]


@pytest.mark.asyncio
async def test_failed_ingestion_job_is_pollable_and_owner_scoped(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    dispatcher = _RecordingDispatcher()
    api_ctx["app"].state.indexing_dispatcher = dispatcher

    headers, user_id = await _register_user(client, "queue-fail@example.com")
    persona_id = await _create_persona(session_factory, user_id)

    ingestion_resp = await client.post(
        "/api/v1/integrations/zip/upload",
        headers=headers,
        data={"persona_id": str(persona_id), "owner_name": "Me"},
        files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
    )
    assert ingestion_resp.status_code == 202
    job_id = ingestion_resp.json()["job_id"]

    _, handler, worker_session_factory = dispatcher.jobs[0]
    await run_indexing_job(
        job_id=uuid.UUID(job_id),
        handler=handler,
        session_factory=worker_session_factory,
    )

    failed_resp = await client.get(
        f"/api/v1/integrations/jobs/{job_id}",
        headers=headers,
    )
    assert failed_resp.status_code == 200
    failed = failed_resp.json()
    assert failed["status"] == "failed"
    assert failed["error"]
    assert failed["completed_at"] is not None

    other_headers, _ = await _register_user(client, "queue-other@example.com")
    forbidden = await client.get(
        f"/api/v1/integrations/jobs/{job_id}",
        headers=other_headers,
    )
    assert forbidden.status_code == 404

    missing = await client.get(
        f"/api/v1/integrations/jobs/{uuid.uuid4()}",
        headers=headers,
    )
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_rag_index_job_failure_is_recorded(api_ctx, monkeypatch):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    dispatcher = _RecordingDispatcher()
    api_ctx["app"].state.indexing_dispatcher = dispatcher

    headers, user_id = await _register_user(client, "queue-rag-fail@example.com")
    persona_id = await _create_persona(session_factory, user_id)

    async def failing_index(**kwargs):
        raise RuntimeError("embedding pipeline failed")

    monkeypatch.setattr(
        ingestion_bridge,
        "index_selected_conversations",
        failing_index,
    )

    index_resp = await client.post(
        "/api/v1/integrations/rag/index",
        headers=headers,
        json={"persona_id": str(persona_id)},
    )
    assert index_resp.status_code == 202
    queued = index_resp.json()
    assert queued["status"] == "pending"
    assert queued["job_type"] == "index_rag"

    job_id, handler, worker_session_factory = dispatcher.jobs[0]
    await run_indexing_job(
        job_id=job_id,
        handler=handler,
        session_factory=worker_session_factory,
    )

    job_resp = await client.get(
        f"/api/v1/integrations/jobs/{job_id}",
        headers=headers,
    )
    assert job_resp.status_code == 200
    assert job_resp.json()["status"] == "failed"
    assert "embedding pipeline failed" in job_resp.json()["error"]
