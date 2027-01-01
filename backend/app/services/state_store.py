"""Short-lived and persistent JSON storage backed by Redis (with in-memory test double)."""

import json
import logging
import time
from typing import Any, Protocol
from urllib.parse import urlparse

from redis.asyncio import Redis

logger = logging.getLogger(__name__)

_LIVE_ENVIRONMENTS = {"production", "prod", "staging", "stage"}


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
    environment: str = "development",
    use_in_memory: bool = False,
) -> StateStore:
    """Build the configured state store, allowing a dev-only memory fallback.

    Hosted Redis (for example ``rediss://`` from Upstash or Redis Cloud) is used
    whenever ``REDIS_URL`` is configured. Local development may run without
    Redis by leaving ``REDIS_URL`` unset or explicitly opting in with
    ``USE_IN_MEMORY_STATE_STORE=true``. Live environments (staging/production)
    must always configure ``REDIS_URL`` and may never use the memory fallback.

    Args:
        redis_url: Redis connection URL, or ``None``/empty when unset.
        environment: Deployment environment name.
        use_in_memory: Whether local in-memory storage was explicitly requested.

    Returns:
        A :class:`RedisStateStore` or :class:`InMemoryStateStore` instance.

    Raises:
        ValueError: If a live environment lacks ``REDIS_URL``, attempts to use
            the in-memory fallback, or provides an unsupported URL scheme.
    """
    normalized_env = (environment or "development").strip().lower()
    is_live = normalized_env in _LIVE_ENVIRONMENTS
    normalized_url = (redis_url or "").strip()

    if use_in_memory:
        if is_live:
            raise ValueError(
                "USE_IN_MEMORY_STATE_STORE is not allowed in staging/production"
            )
        logger.warning(
            "USE_IN_MEMORY_STATE_STORE enabled; using in-memory state store for %s",
            normalized_env,
        )
        return InMemoryStateStore()

    if not normalized_url:
        if is_live:
            raise ValueError("REDIS_URL must be configured in staging/production")
        logger.warning(
            "REDIS_URL is unset; using in-memory state store for %s",
            normalized_env,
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
