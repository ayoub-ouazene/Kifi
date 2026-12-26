from collections.abc import AsyncGenerator

import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.dependencies import get_db, get_session_factory
from app.main import create_app
from app.services.state_store import InMemoryStateStore
from db.models import Base
from rag_bridge import RAGWebSocketBridge


def _enable_sqlite_fk(dbapi_conn, _connection_record) -> None:
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@pytest_asyncio.fixture
async def test_env(monkeypatch):
    fernet_key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_EXPIRE_MINUTES", "60")
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEY", fernet_key)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    monkeypatch.setenv(
        "ALLOWED_REDIRECT_URLS", "http://localhost:3000,http://localhost:8000"
    )
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "google-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "google-client-secret")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI", "http://localhost:8000/auth/google/callback"
    )
    monkeypatch.setenv("META_APP_ID", "meta-app-id")
    monkeypatch.setenv("META_APP_SECRET", "meta-app-secret")
    monkeypatch.setenv("META_REDIRECT_URI", "http://localhost:8000/auth/meta/callback")
    monkeypatch.setenv("TELEGRAM_API_ID", "123456")
    monkeypatch.setenv("TELEGRAM_API_HASH", "test-telegram-hash")
    monkeypatch.setenv("REDDIT_CLIENT_ID", "reddit-client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "reddit-client-secret")
    monkeypatch.setenv(
        "REDDIT_REDIRECT_URI",
        "http://localhost:8000/api/v1/integrations/reddit/callback",
    )
    monkeypatch.setenv("REDDIT_USER_AGENT", "web:kifi-app:v1.0.0 (by /u/kifi_dev)")
    return {"fernet_key": fernet_key}


@pytest_asyncio.fixture
async def api_ctx(test_env):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    event.listen(engine.sync_engine, "connect", _enable_sqlite_fk)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    store = InMemoryStateStore()
    rag_bridge = RAGWebSocketBridge(
        ws_url="ws://localhost:8001/ws/inference",
        api_key="test-rag-ws-key",
    )
    app = create_app(state_store=store, rag_bridge=rag_bridge)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield {
            "client": client,
            "store": store,
            "session_factory": session_factory,
            "fernet_key": test_env["fernet_key"],
            "app": app,
        }

    await store.close()
    await engine.dispose()
