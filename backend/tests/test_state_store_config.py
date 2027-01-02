"""Tests for optional Redis fallback and hosted Redis URL configuration."""

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.dependencies import get_db
from app.main import create_app
from app.services.state_store import (
    InMemoryStateStore,
    RedisStateStore,
    create_state_store,
    resolve_reachable_state_store,
)


@pytest.mark.parametrize("redis_url", [None, "", "   "])
async def test_unset_redis_url_falls_back_to_memory(redis_url: str | None) -> None:
    store = create_state_store(redis_url=redis_url)
    assert isinstance(store, InMemoryStateStore)
    await store.set_json("key", {"ok": True}, ttl_seconds=60)
    assert await store.get_json("key") == {"ok": True}
    await store.close()


async def test_explicit_memory_opt_in_overrides_configured_url() -> None:
    store = create_state_store(
        redis_url="rediss://default:secret@example.upstash.io:6379/0",
        use_in_memory=True,
    )
    assert isinstance(store, InMemoryStateStore)
    await store.close()


async def test_require_redis_rejects_missing_or_memory_fallback() -> None:
    with pytest.raises(ValueError, match="REDIS_URL must be configured"):
        create_state_store(redis_url="", require_redis=True)

    with pytest.raises(ValueError, match="USE_IN_MEMORY_STATE_STORE"):
        create_state_store(
            redis_url="rediss://default:secret@example.upstash.io:6379/0",
            use_in_memory=True,
            require_redis=True,
        )


async def test_hosted_rediss_url_builds_redis_store(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeRedis:
        async def ping(self) -> bool:
            return True

        async def aclose(self) -> None:
            calls.append(("closed", {}))

    def fake_from_url(url: str, **kwargs: object) -> FakeRedis:
        calls.append((url, kwargs))
        return FakeRedis()

    monkeypatch.setattr(
        "app.services.state_store.Redis.from_url",
        staticmethod(fake_from_url),
    )
    store = create_state_store(
        redis_url="rediss://default:secret@example.upstash.io:6379/0",
        require_redis=True,
    )
    assert isinstance(store, RedisStateStore)
    resolved = await resolve_reachable_state_store(store, require_redis=True)
    assert resolved is store
    assert calls[0] == (
        "rediss://default:secret@example.upstash.io:6379/0",
        {"decode_responses": True},
    )
    await store.close()
    assert calls[-1] == ("closed", {})


async def test_unreachable_redis_falls_back_to_memory_when_optional(
    monkeypatch,
) -> None:
    closed = False

    class FailingRedis:
        async def ping(self) -> bool:
            raise ConnectionError("Redis offline")

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    monkeypatch.setattr(
        "app.services.state_store.Redis.from_url",
        staticmethod(lambda _url, **_kwargs: FailingRedis()),
    )
    candidate = create_state_store(redis_url="redis://localhost:6379/0")
    assert isinstance(candidate, RedisStateStore)

    resolved = await resolve_reachable_state_store(candidate, require_redis=False)
    assert closed is True
    assert isinstance(resolved, InMemoryStateStore)
    await resolved.close()


async def test_unreachable_redis_raises_when_required(monkeypatch) -> None:
    class FailingRedis:
        async def ping(self) -> bool:
            raise ConnectionError("Redis offline")

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(
        "app.services.state_store.Redis.from_url",
        staticmethod(lambda _url, **_kwargs: FailingRedis()),
    )
    candidate = create_state_store(
        redis_url="redis://localhost:6379/0",
        require_redis=True,
    )
    with pytest.raises(ConnectionError):
        await resolve_reachable_state_store(candidate, require_redis=True)


async def test_invalid_redis_url_scheme_is_rejected() -> None:
    with pytest.raises(ValueError, match="REDIS_URL must use"):
        create_state_store(redis_url="http://localhost:6379/0")
    with pytest.raises(ValueError, match="hostname"):
        create_state_store(redis_url="rediss://")


async def test_lifespan_falls_back_to_memory_and_health_passes_without_redis(
    monkeypatch,
) -> None:
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.delenv("USE_IN_MEMORY_STATE_STORE", raising=False)
    monkeypatch.delenv("REQUIRE_REDIS", raising=False)
    monkeypatch.setenv("RAG_WS_API_KEY", "")

    mem_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    session_factory = async_sessionmaker(
        mem_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with app.router.lifespan_context(app):
            assert isinstance(app.state.state_store, InMemoryStateStore)
            transport = ASGITransport(app=app)
            async with AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as c:
                resp = await c.get("/health")
                assert resp.status_code == 200
                assert resp.json() == {
                    "status": "ok",
                    "database": "ok",
                    "redis": "ok",
                }
    finally:
        await mem_engine.dispose()
