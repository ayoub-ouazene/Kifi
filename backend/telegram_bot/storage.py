"""Configurable aiogram FSM storage helpers backed by Redis or Memory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from urllib.parse import urlparse

from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


def is_valid_redis_url(redis_url: str | None) -> bool:
    """Return ``True`` when *redis_url* is a syntactically valid Redis URI."""
    cleaned = (redis_url or "").strip()
    if not cleaned:
        return False
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"redis", "rediss", "unix"}:
        return False
    return not (parsed.scheme in {"redis", "rediss"} and not parsed.hostname)


def create_bot_fsm_storage(
    redis_url: str | None,
    *,
    use_in_memory: bool = False,
) -> BaseStorage:
    """Return ``RedisStorage`` when a valid *redis_url* is enabled, else ``MemoryStorage``."""
    cleaned = (redis_url or "").strip()
    if use_in_memory or not is_valid_redis_url(cleaned):
        return MemoryStorage()
    return RedisStorage.from_url(cleaned)


async def resolve_reachable_fsm_storage(
    storage: BaseStorage,
    *,
    require_redis: bool = False,
    timeout_seconds: float = 2.0,
) -> BaseStorage:
    """Verify Redis connectivity on ``RedisStorage`` and fall back to memory if unreachable."""
    if not isinstance(storage, RedisStorage):
        return storage
    try:
        pong = await asyncio.wait_for(storage.redis.ping(), timeout=timeout_seconds)
    except (OSError, RedisError, TimeoutError) as exc:
        if require_redis:
            raise
        logger.warning(
            "Bot Redis FSM storage unreachable (%s); falling back to MemoryStorage",
            exc,
        )
        with contextlib.suppress(Exception):
            await storage.close()
        return MemoryStorage()

    if not pong:
        if require_redis:
            raise ConnectionError("Bot Redis FSM storage failed PING check")
        logger.warning("Bot Redis FSM storage failed PING; falling back to MemoryStorage")
        with contextlib.suppress(Exception):
            await storage.close()
        return MemoryStorage()
    return storage
