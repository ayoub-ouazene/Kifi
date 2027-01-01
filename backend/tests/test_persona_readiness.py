"""A persona becomes ``ready`` only from a passing pre-deployment verification."""

import hashlib
import uuid

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.schemas.verification import AgentVerificationResult
from app.services.developer_inference import (
    AgentNotReadyError,
    authorize_persona_access,
)
from app.services.persona_readiness import apply_verification
from app.services.persona_service import PersonaNotFoundError
from db.models import AuthProvider, Base, Persona, PersonaStatus, User

API_KEY = "kifi-test-developer-key"

PASSED = AgentVerificationResult(passed=True, status="ready", indexed_examples=42)
FAILED = AgentVerificationResult(
    passed=False,
    status="failed",
    failures=["style-arabizi-greeting: uses MSA instead of Darija: ماذا"],
    indexed_examples=42,
)


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def persona(session_factory):
    async with session_factory() as session:
        user = User(
            email=f"{uuid.uuid4().hex[:8]}@example.com",
            auth_provider=AuthProvider.local,
        )
        session.add(user)
        await session.flush()
        persona = Persona(
            user_id=user.id,
            name="Sami",
            api_key_hash=hashlib.sha256(API_KEY.encode()).hexdigest(),
        )
        session.add(persona)
        await session.commit()
        return persona


async def _apply(session_factory, persona, result, user_id=None):
    async with session_factory() as session:
        return await apply_verification(
            session,
            user_id=user_id or persona.user_id,
            persona_id=persona.id,
            result=result,
        )


async def test_new_persona_is_not_ready(persona):
    assert persona.status is PersonaStatus.pending


async def test_passing_verification_marks_ready(session_factory, persona):
    updated = await _apply(session_factory, persona, PASSED)
    assert updated.status is PersonaStatus.ready


async def test_failed_verification_does_not_mark_ready(session_factory, persona):
    updated = await _apply(session_factory, persona, FAILED)
    assert updated.status is PersonaStatus.failed


async def test_failed_reverification_takes_a_ready_persona_offline(
    session_factory, persona
):
    await _apply(session_factory, persona, PASSED)
    updated = await _apply(session_factory, persona, FAILED)
    assert updated.status is PersonaStatus.failed


async def test_other_users_persona_is_not_touched(session_factory, persona):
    with pytest.raises(PersonaNotFoundError):
        await _apply(session_factory, persona, PASSED, user_id=uuid.uuid4())
    async with session_factory() as session:
        assert (await session.get(Persona, persona.id)).status is PersonaStatus.pending


async def test_failed_persona_cannot_answer_and_passed_one_can(
    session_factory, persona, test_env
):
    settings = get_settings()
    await _apply(session_factory, persona, FAILED)
    async with session_factory() as session:
        with pytest.raises(AgentNotReadyError):
            await authorize_persona_access(
                session=session,
                persona_id=persona.id,
                settings=settings,
                api_key=API_KEY,
            )

    await _apply(session_factory, persona, PASSED)
    async with session_factory() as session:
        authorized = await authorize_persona_access(
            session=session, persona_id=persona.id, settings=settings, api_key=API_KEY
        )
        assert authorized.id == persona.id


@pytest.mark.parametrize(
    "payload",
    [
        {"passed": True, "status": "failed"},
        {"passed": False, "status": "ready", "failures": ["x"]},
        {"passed": True, "status": "ready", "failures": ["leftover"]},
        {"passed": False, "status": "failed"},
        {"passed": True, "status": "pending"},
    ],
)
def test_contradictory_results_are_rejected(payload):
    with pytest.raises(ValidationError):
        AgentVerificationResult(**payload)


def test_extra_report_fields_are_ignored():
    result = AgentVerificationResult(
        passed=False,
        status="failed",
        failures=["x"],
        probes=[{"probe_id": "p"}],
        persona_name="Sami",
    )
    assert result.failures == ["x"]
