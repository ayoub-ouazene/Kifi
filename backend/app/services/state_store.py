"""Short-lived and persistent JSON storage backed by Redis or in-memory fallback."""

import asyncio
import contextlib
import json
import logging
import time
from typing import Any, Protocol
from urllib.parse import urlparse

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


class StateStore(Protocol):
    """Protocol for async JSON key-value storage with optional TTL."""

    async def set_json(
        self, key: str, value: dict[str, Any], ttl_seconds: int | None = None
    ) -> None:
        """Store a JSON-serializable dictionary under *key*."""
        ...

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """Retrieve a JSON dictionary by *key*, or ``None`` if absent/expired."""
        ...

    async def delete(self, key: str) -> None:
        """Delete *key* if present."""
        ...

    async def ping(self) -> bool:
        """Return ``True`` if the backing store is reachable."""
        ...

    async def close(self) -> None:
        """Release any open client connections."""
        ...


def create_state_store(
    *,
    redis_url: str | None,
    use_in_memory: bool = False,
    require_redis: bool = False,
) -> StateStore:
    """Create the configured state store, falling back to memory when Redis is unset.

    Args:
        redis_url: Redis connection URL (``redis://``, ``rediss://``, or
            ``unix://``), or blank/``None`` when Redis is unavailable.
        use_in_memory: Explicit opt-in to use :class:`InMemoryStateStore`.
        require_redis: When ``True``, raise ``ValueError`` instead of using the
            in-memory fallback if Redis is missing or disabled.

    Returns:
        A :class:`RedisStateStore` or :class:`InMemoryStateStore` instance.

    Raises:
        ValueError: If ``require_redis`` blocks fallback or *redis_url* is invalid.
    """
    if use_in_memory:
        if require_redis:
            raise ValueError(
                "USE_IN_MEMORY_STATE_STORE cannot be enabled when REQUIRE_REDIS=true"
            )
        logger.warning(
            "USE_IN_MEMORY_STATE_STORE enabled; using InMemoryStateStore fallback"
        )
        return InMemoryStateStore()

    normalized_url = (redis_url or "").strip()
    if not normalized_url:
        if require_redis:
            raise ValueError("REDIS_URL must be configured when REQUIRE_REDIS=true")
        logger.warning(
            "REDIS_URL is unset; using InMemoryStateStore fallback until Redis is configured"
        )
        return InMemoryStateStore()

    parsed = urlparse(normalized_url)
    if parsed.scheme not in {"redis", "rediss", "unix"}:
        raise ValueError(
            "REDIS_URL must use the redis://, rediss://, or unix:// scheme"
        )
    if parsed.scheme in {"redis", "rediss"} and not parsed.hostname:
        raise ValueError("REDIS_URL must include a hostname")

    return RedisStateStore(normalized_url)


async def resolve_reachable_state_store(
    store: StateStore,
    *,
    require_redis: bool = False,
    timeout_seconds: float = 2.0,
) -> StateStore:
    """Verify *store* reachability and fall back to memory if Redis is unreachable.

    Args:
        store: Candidate :class:`StateStore` built at startup.
        require_redis: When ``True``, propagate connectivity errors instead of
            falling back to :class:`InMemoryStateStore`.
        timeout_seconds: Maximum seconds to wait for the startup ``PING`` check.

    Returns:
        The live *store* when reachable, or a fresh :class:`InMemoryStateStore`.
    """
    if not isinstance(store, RedisStateStore):
        return store

    try:
        reachable = await asyncio.wait_for(store.ping(), timeout=timeout_seconds)
    except (OSError, RedisError, TimeoutError) as exc:
        if require_redis:
            raise
        logger.warning(
            "Configured Redis store is unreachable (%s); falling back to InMemoryStateStore",
            exc,
        )
        with contextlib.suppress(Exception):
            await store.close()
        return InMemoryStateStore()

    if not reachable:
        if require_redis:
            raise ConnectionError("Configured Redis store did not respond to PING")
        logger.warning(
            "Configured Redis store failed PING check; falling back to InMemoryStateStore"
        )
        with contextlib.suppress(Exception):
            await store.close()
        return InMemoryStateStore()

    return store


class RedisStateStore:
    """Async Redis-backed JSON store for OAuth states, Telegram challenges, and tokens."""

    def __init__(self, redis_url: str) -> None:
        """Initialize an async Redis client from *redis_url*.

        Args:
            redis_url: Redis connection URL (e.g. ``redis://localhost:6379/0``
                or ``rediss://user:password@host:6379/0``).
        """
        self._client: Redis = Redis.from_url(redis_url, decode_responses=True)

    async def set_json(
        self,
        key: str,
        value: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> None:
        """Serialize *value* as JSON and save it under *key* with optional TTL.

        Args:
            key: Redis key name.
            value: Dictionary payload to store.
            ttl_seconds: Optional expiration time in seconds.
        """
        payload = json.dumps(value)
        if ttl_seconds is not None:
            await self._client.set(key, payload, ex=ttl_seconds)
        else:
            await self._client.set(key, payload)

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """Load and deserialize JSON stored at *key*.

        Args:
            key: Redis key name.

        Returns:
            Decoded dictionary or ``None`` if not found.
        """
        raw = await self._client.get(key)
        if raw is None:
            return None
        return json.loads(raw)

    async def delete(self, key: str) -> None:
        """Remove *key* from Redis.

        Args:
            key: Redis key name.
        """
        await self._client.delete(key)

    async def ping(self) -> bool:
        """Check Redis connectivity with ``PING``.

        Returns:
            ``True`` when Redis responds.
        """
        return bool(await self._client.ping())

    async def close(self) -> None:
        """Close the underlying Redis connection pool."""
        await self._client.aclose()


class InMemoryStateStore:
    """Simple in-memory store matching :class:`RedisStateStore` for unit tests."""

    def __init__(self) -> None:
        """Initialize an empty in-memory key-value dictionary."""
        self._data: dict[str, tuple[str, float | None]] = {}

    async def set_json(
        self,
        key: str,
        value: dict[str, Any],
        ttl_seconds: int | None = None,
    ) -> None:
        """Store JSON payload with optional monotonic expiration timestamp."""
        expires_at = time.monotonic() + ttl_seconds if ttl_seconds is not None else None
        self._data[key] = (json.dumps(value), expires_at)

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """Return stored payload if present and not expired."""
        entry = self._data.get(key)
        if entry is None:
            return None
        raw, expires_at = entry
        if expires_at is not None and time.monotonic() >= expires_at:
            self._data.pop(key, None)
            return None
        return json.loads(raw)

    async def delete(self, key: str) -> None:
        """Delete *key* if present."""
        self._data.pop(key, None)

    async def ping(self) -> bool:
        """Always return ``True`` for the in-memory store."""
        return True

    async def close(self) -> None:
        """Clear stored entries."""
        self._data.clear()
