"""Fixtures for the merge tests. See README.md in this folder for how to run them."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

import merge_helpers  # noqa: F401  (puts backend/ and knowledge_pipeline/src on sys.path)
from merge_helpers import FakeEmbedder, load_step

from qdrant_client import QdrantClient  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from db.models import AuthProvider, Base, Persona, User  # noqa: E402
from kifi_knwolegde_pipeline import embeddings, settings as settings_module, vector_db  # noqa: E402
from kifi_knwolegde_pipeline.vector_db import QdrantVectorStore  # noqa: E402

LIVE_QDRANT_URL = os.environ.get("KIFI_MERGE_QDRANT_URL", "http://localhost:6333")
VECTOR_SIZE = 8
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


# -- step modules (imported once, zenml/llm_twin faked) ----------------------
@pytest.fixture(scope="session")
def steps():
    return {name: load_step(name) for name in ("chunk", "embed", "load")}


# -- backend warehouse on in-memory SQLite -------------------------------------
@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def make_persona(session_factory):
    async def _make(email: str | None = None, name: str = "Persona") -> tuple[uuid.UUID, uuid.UUID]:
        async with session_factory() as session:
            user = User(email=email or f"{uuid.uuid4().hex[:8]}@example.com", auth_provider=AuthProvider.local)
            session.add(user)
            await session.flush()
            persona = Persona(user_id=user.id, name=name)
            session.add(persona)
            await session.commit()
            return user.id, persona.id

    return _make


FILLER_MESSAGES = 100  # clean_messages() drops conversations with < 100 messages


def conversation(owner: str, friend: str, turns: list[tuple[str, str]], start: datetime = T0, gap_min: int = 5):
    """Raw ``MessagesDocument`` dict: ``turns`` is ``[("friend"|"owner", text), ...]``.

    ``FILLER_MESSAGES`` older messages are prepended so the conversation survives
    ``clean_messages``' 100-message minimum. They are 2 h apart (more than the
    chunker's 45 min reply/context windows) and end a day before ``start``, so
    they never form an anchor/reply pair or show up as context.
    """
    messages = []
    filler_start = start - timedelta(days=1, hours=2 * FILLER_MESSAGES)
    for i in range(FILLER_MESSAGES):
        ts = filler_start + timedelta(hours=2 * i)
        messages.append(
            {
                "sender_name": owner if i % 2 else friend,
                "timestamp_ms": int(ts.timestamp() * 1000),
                "content": f"older message number {i}",
            }
        )
    for i, (who, text) in enumerate(turns):
        ts = start + timedelta(minutes=gap_min * i)
        messages.append(
            {
                "sender_name": owner if who == "owner" else friend,
                "timestamp_ms": int(ts.timestamp() * 1000),
                "content": text,
            }
        )
    return {"participant_name": friend, "messages": messages}


# -- vector store ----------------------------------------------------------------
@pytest.fixture
def embedder():
    return FakeEmbedder(dimension=VECTOR_SIZE)


@pytest.fixture
def qdrant_memory():
    client = QdrantClient(location=":memory:")
    yield client
    client.close()


@pytest.fixture
def store(qdrant_memory):
    s = QdrantVectorStore(qdrant_memory, f"merge_{uuid.uuid4().hex[:8]}")
    s.ensure_collection(VECTOR_SIZE)
    return s


@pytest.fixture
def wire_pipeline(monkeypatch, store, embedder):
    """Point the embed/load steps at the fake embedder and the test store."""
    monkeypatch.setattr(embeddings, "get_embedder", lambda settings=None: embedder)
    monkeypatch.setattr(vector_db, "get_vector_store", lambda settings=None: store)
    monkeypatch.setattr(
        settings_module, "get_settings", lambda: settings_module.Settings(qdrant_collection=store.collection_name)
    )
    return store


@pytest.fixture
def live_qdrant():
    client = QdrantClient(url=LIVE_QDRANT_URL, api_key=os.environ.get("KIFI_QDRANT_API_KEY") or None, timeout=5)
    try:
        client.get_collections()
    except Exception as exc:  # noqa: BLE001
        client.close()
        pytest.skip(f"no Qdrant at {LIVE_QDRANT_URL} ({exc.__class__.__name__}); run `docker compose up -d qdrant`")
    created: list[str] = []
    yield client, created
    for name in created:
        client.delete_collection(name)
    client.close()
