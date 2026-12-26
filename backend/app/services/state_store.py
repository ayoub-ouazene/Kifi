"""Short-lived and persistent JSON storage backed by Redis (with in-memory test double)."""

import json
import time
from typing import Any, Protocol

from redis.asyncio import Redis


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


class RedisStateStore:
    """Async Redis-backed JSON store for OAuth states, Telegram challenges, and tokens."""

    def __init__(self, redis_url: str) -> None:
        """Initialize an async Redis client from *redis_url*.

        Args:
            redis_url: Redis connection URL (e.g. ``redis://localhost:6379/0``).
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
