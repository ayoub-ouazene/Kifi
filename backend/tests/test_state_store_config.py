"""Tests for state-store selection, hosted Redis URLs, and dev fallback."""

import pytest

from app.main import create_app
from app.services.state_store import (
    InMemoryStateStore,
    RedisStateStore,
    create_state_store,
)


@pytest.mark.parametrize("redis_url", [None, "", "   "])
async def test_unset_redis_url_uses_memory_in_development(redis_url):
    store = create_state_store(redis_url=redis_url, environment="development")
    assert isinstance(store, InMemoryStateStore)
    await store.set_json("key", {"ok": True}, ttl_seconds=60)
    assert await store.get_json("key") == {"ok": True}
    await store.close()


async def test_explicit_memory_opt_in_overrides_configured_url():
    store = create_state_store(
        redis_url="rediss://default:secret@example.upstash.io:6379/0",
        environment="development",
        use_in_memory=True,
    )
    assert isinstance(store, InMemoryStateStore)
    await store.close()


@pytest.mark.parametrize("environment", ["production", "prod", "staging", "stage"])
@pytest.mark.parametrize("use_in_memory", [False, True])
async def test_live_environments_refuse_memory_fallback(environment, use_in_memory):
    with pytest.raises(ValueError):
        create_state_store(
            redis_url="",
            environment=environment,
            use_in_memory=use_in_memory,
        )


async def test_hosted_rediss_url_builds_redis_store(monkeypatch):
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeRedis:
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
        environment="production",
    )
    assert isinstance(store, RedisStateStore)
    assert calls[0] == (
        "rediss://default:secret@example.upstash.io:6379/0",
        {"decode_responses": True},
    )
    await store.close()
    assert calls[-1] == ("closed", {})


async def test_invalid_redis_url_scheme_is_rejected():
    with pytest.raises(ValueError, match="REDIS_URL must use"):
        create_state_store(
            redis_url="http://localhost:6379/0",
            environment="development",
        )
    with pytest.raises(ValueError, match="hostname"):
        create_state_store(
            redis_url="rediss://",
            environment="development",
        )


async def test_lifespan_uses_memory_fallback_when_redis_url_unset(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.delenv("USE_IN_MEMORY_STATE_STORE", raising=False)
    monkeypatch.setenv("RAG_WS_API_KEY", "")

    app = create_app()
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.state_store, InMemoryStateStore)
        assert await app.state.state_store.ping() is True


async def test_lifespan_rejects_missing_redis_url_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.delenv("USE_IN_MEMORY_STATE_STORE", raising=False)
    monkeypatch.setenv("RAG_WS_API_KEY", "")

    app = create_app()
    with pytest.raises(ValueError, match="REDIS_URL must be configured"):
        async with app.router.lifespan_context(app):
            pass
