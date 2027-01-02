"""Injectable Protocols and lightweight in-memory defaults for live adapters."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from pydantic import ValidationError
from redis.exceptions import RedisError

from telegram_bot.auto_reply import ContactKey

from .exceptions import UnsupportedPlatformError
from .schemas import (
    BusinessConnectionRecord,
    IncomingMessageEvent,
    MetaAuthMode,
    OutgoingReplyResult,
)

logger = logging.getLogger(__name__)

BurstFlushCallback = Callable[[list[IncomingMessageEvent]], Awaitable[Any]]


class AccountResolver(Protocol):
    """Maps platform account IDs to tenant IDs and retrieves outbound credentials."""

    async def resolve_account(
        self, platform: str, account_id: str
    ) -> tuple[str, str] | None:
        """Return ``(workspace_id, persona_id)`` or ``None`` if unmapped."""
        ...

    async def get_outbound_token(
        self, workspace_id: str, platform: str, account_id: str
    ) -> str | None:
        """Return the outbound API access token (or session token) if available."""
        ...


class InMemoryAccountResolver:
    """In-memory :class:`AccountResolver` for standalone testing."""

    def __init__(self) -> None:
        """Initialize empty account, token, and Meta auth-mode registries."""
        self._accounts: dict[tuple[str, str], tuple[str, str]] = {}
        self._tokens: dict[tuple[str, str, str], str] = {}
        self._meta_modes: dict[tuple[str, str, str], MetaAuthMode] = {}

    def register_account(
        self,
        *,
        platform: str,
        account_id: str,
        workspace_id: str,
        persona_id: str,
        outbound_token: str | None = None,
        meta_auth_mode: MetaAuthMode | None = None,
    ) -> None:
        """Register an account mapping, optional token, and Meta auth mode."""
        norm_plat = platform.strip().lower()
        self._accounts[(norm_plat, account_id)] = (workspace_id, persona_id)
        if outbound_token is not None:
            self._tokens[(workspace_id, norm_plat, account_id)] = outbound_token
        if meta_auth_mode is not None:
            self._meta_modes[(workspace_id, norm_plat, account_id)] = meta_auth_mode

    async def resolve_account(
        self, platform: str, account_id: str
    ) -> tuple[str, str] | None:
        """Look up ``(workspace_id, persona_id)`` for ``(platform, account_id)``."""
        return self._accounts.get((platform.strip().lower(), account_id))

    async def get_outbound_token(
        self, workspace_id: str, platform: str, account_id: str
    ) -> str | None:
        """Look up the configured outbound token."""
        return self._tokens.get((workspace_id, platform.strip().lower(), account_id))

    async def get_meta_auth_mode(
        self, workspace_id: str, platform: str, account_id: str
    ) -> MetaAuthMode:
        """Return Meta auth mode (``instagram_login`` default for IG, else ``facebook_page``)."""
        norm_plat = platform.strip().lower()
        explicit = self._meta_modes.get((workspace_id, norm_plat, account_id))
        if explicit is not None:
            return explicit
        return "instagram_login" if norm_plat == "instagram" else "facebook_page"


class BusinessConnectionStore(Protocol):
    """Persists Telegram Business Bot ``business_connection`` records."""

    async def upsert_connection(self, record: BusinessConnectionRecord) -> None:
        """Insert or update a Telegram Business Bot connection record."""
        ...

    async def get_connection(
        self, business_connection_id: str
    ) -> BusinessConnectionRecord | None:
        """Return the stored record for *business_connection_id*, or ``None``."""
        ...

    async def get_connection_by_user_chat_id(
        self, user_chat_id: int
    ) -> BusinessConnectionRecord | None:
        """Return the latest stored record for an owner's *user_chat_id*, if any."""
        ...


class InMemoryBusinessConnectionStore:
    """Default in-memory :class:`BusinessConnectionStore` for standalone testing."""

    def __init__(self) -> None:
        """Initialize an empty connection map."""
        self._records: dict[str, BusinessConnectionRecord] = {}

    async def upsert_connection(self, record: BusinessConnectionRecord) -> None:
        """Save a deep copy of *record* keyed by ``business_connection_id``."""
        self._records[record.business_connection_id] = record.model_copy(deep=True)

    async def get_connection(
        self, business_connection_id: str
    ) -> BusinessConnectionRecord | None:
        """Return a deep copy of the stored connection record, or ``None``."""
        rec = self._records.get(business_connection_id)
        return rec.model_copy(deep=True) if rec is not None else None

    async def get_connection_by_user_chat_id(
        self, user_chat_id: int
    ) -> BusinessConnectionRecord | None:
        """Return the most recently stored record matching *user_chat_id*."""
        for rec in reversed(list(self._records.values())):
            if rec.user_chat_id == user_chat_id:
                return rec.model_copy(deep=True)
        return None


class DeduplicationStore(Protocol):
    """Idempotent store preventing duplicate processing of webhook retries."""

    async def mark_seen_if_new(
        self, platform: str, account_id: str, message_id: str
    ) -> bool:
        """Return ``True`` on first sighting; ``False`` if already seen."""
        ...


class InMemoryDeduplicationStore:
    """TTL-backed in-memory :class:`DeduplicationStore` for local testing."""

    def __init__(self, ttl_seconds: float = 3600.0) -> None:
        """Initialize an empty TTL deduplication map."""
        self._ttl_seconds = max(1.0, ttl_seconds)
        self._seen: dict[tuple[str, str, str], float] = {}

    def _evict_expired(self, now: float) -> None:
        expired = [k for k, expires_at in self._seen.items() if expires_at <= now]
        for key in expired:
            del self._seen[key]

    async def mark_seen_if_new(
        self, platform: str, account_id: str, message_id: str
    ) -> bool:
        """Atomically record ``(platform, account_id, message_id)`` if unseen."""
        now = time.monotonic()
        self._evict_expired(now)
        key = (platform.strip().lower(), account_id, message_id)
        if key in self._seen:
            return False
        self._seen[key] = now + self._ttl_seconds
        return True


class ConversationHistoryProvider(Protocol):
    """Provides recent conversation turns formatted for ``InferenceRequest``."""

    async def get_recent_history(
        self, key: ContactKey, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return up to *limit* turns with ``sender``, ``text``, ``timestamp`` keys."""
        ...


class InMemoryConversationHistoryProvider:
    """In-memory :class:`ConversationHistoryProvider` for standalone testing."""

    def __init__(self) -> None:
        """Initialize an empty history dictionary."""
        self._history: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    def seed_history(self, key: ContactKey, turns: list[dict[str, Any]]) -> None:
        """Pre-load recent turns for *key*."""
        self._history[key.as_tuple()] = [dict(t) for t in turns]

    async def get_recent_history(
        self, key: ContactKey, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return the last *limit* turns stored for *key*."""
        turns = self._history.get(key.as_tuple(), [])
        return [dict(t) for t in turns[-limit:]]


class TelegramChatIdProvider(Protocol):
    """Resolves a workspace's linked Telegram escalation-bot ``chat_id``."""

    async def get_linked_chat_id(self, workspace_id: str) -> int | None:
        """Return the linked Telegram ``chat_id`` for *workspace_id*, or ``None``."""
        ...


class InMemoryTelegramChatIdProvider:
    """In-memory :class:`TelegramChatIdProvider` for standalone testing."""

    def __init__(self) -> None:
        """Initialize an empty workspace -> chat_id mapping."""
        self._mapping: dict[str, int] = {}

    def link(self, workspace_id: str, telegram_chat_id: int) -> None:
        """Bind *workspace_id* to *telegram_chat_id*."""
        self._mapping[workspace_id] = telegram_chat_id

    async def get_linked_chat_id(self, workspace_id: str) -> int | None:
        """Return linked Telegram ``chat_id`` or ``None``."""
        return self._mapping.get(workspace_id)


class BurstDebouncer(Protocol):
    """Injectable per-contact debouncer interface (swappable with Moncef's)."""

    async def submit(
        self,
        event: IncomingMessageEvent,
        flush_cb: BurstFlushCallback,
    ) -> None:
        """Buffer *event* and invoke *flush_cb* once the burst window completes."""
        ...

    async def shutdown(self) -> None:
        """Cancel all pending timers and clear internal buffers cleanly."""
        ...


class SlidingWindowDebouncer:
    """Default per-contact sliding-window debouncer capped at ``max_burst_messages``."""

    def __init__(
        self,
        *,
        debounce_seconds: float = 3.0,
        max_burst_messages: int = 10,
    ) -> None:
        """Initialize sliding-window debounce duration and burst cap."""
        self._debounce_seconds = max(0.0, debounce_seconds)
        self._max_burst_messages = max(1, max_burst_messages)
        self._buffers: dict[tuple[str, str, str], list[IncomingMessageEvent]] = {}
        self._tasks: dict[tuple[str, str, str], asyncio.Task[None]] = {}

    def _key_for(self, event: IncomingMessageEvent) -> tuple[str, str, str]:
        return (event.workspace_id, event.platform, event.contact_id)

    async def _delayed_flush(
        self,
        key: tuple[str, str, str],
        flush_cb: BurstFlushCallback,
    ) -> None:
        try:
            await asyncio.sleep(self._debounce_seconds)
        except asyncio.CancelledError:
            return
        batch = self._buffers.pop(key, [])
        self._tasks.pop(key, None)
        if batch:
            await flush_cb(batch)

    async def submit(
        self,
        event: IncomingMessageEvent,
        flush_cb: BurstFlushCallback,
    ) -> None:
        """Buffer *event*, resetting the sliding timer or flushing at cap."""
        key = self._key_for(event)
        existing_task = self._tasks.pop(key, None)
        if existing_task is not None and not existing_task.done():
            existing_task.cancel()

        buf = self._buffers.setdefault(key, [])
        buf.append(event)

        if len(buf) >= self._max_burst_messages:
            batch = self._buffers.pop(key, [])
            await flush_cb(batch)
            return

        self._tasks[key] = asyncio.create_task(self._delayed_flush(key, flush_cb))

    async def shutdown(self) -> None:
        """Cancel all pending debounce timers cleanly without leaking tasks."""
        tasks = list(self._tasks.values())
        self._tasks.clear()
        self._buffers.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


class ServerlessDebouncer:
    """Serverless-safe ``BurstDebouncer`` for Vercel / stateless runtimes.

    Never leaves orphan ``asyncio.create_task`` timers behind after HTTP `200`.
    When *redis_client* is supplied and ``debounce_seconds > 0``, incoming bursts
    are buffered in Redis and flushed cleanly by the latest arriving invocation;
    when Redis is unconfigured or unavailable, events flush immediately inline.
    """

    def __init__(
        self,
        *,
        debounce_seconds: float = 3.0,
        max_burst_messages: int = 10,
        redis_client: Any | None = None,
        owns_redis: bool = False,
        key_prefix: str = "kifi:burst",
    ) -> None:
        """Initialize serverless debounce window, burst cap, and optional Redis client."""
        self._debounce_seconds = max(0.0, debounce_seconds)
        self._max_burst_messages = max(1, max_burst_messages)
        self._redis = redis_client
        self._owns_redis = owns_redis
        self._key_prefix = key_prefix.strip(":") or "kifi:burst"

    def _keys_for(self, event: IncomingMessageEvent) -> tuple[str, str]:
        base = f"{self._key_prefix}:{event.workspace_id}:{event.platform}:{event.contact_id}"
        return f"{base}:events", f"{base}:gen"

    async def submit(
        self,
        event: IncomingMessageEvent,
        flush_cb: BurstFlushCallback,
    ) -> None:
        """Coalesce via Redis when available, or flush inline before request exit."""
        if self._redis is None or self._debounce_seconds <= 0:
            await flush_cb([event])
            return

        events_key, gen_key = self._keys_for(event)
        my_gen = uuid.uuid4().hex
        ttl = max(30, int(self._debounce_seconds * 4) + 15)

        try:
            await self._redis.rpush(events_key, event.model_dump_json())
            await self._redis.expire(events_key, ttl)
            await self._redis.set(gen_key, my_gen, ex=ttl)
            queued_len = int(await self._redis.llen(events_key) or 0)
        except (OSError, RedisError, TimeoutError, TypeError, ValueError) as exc:
            logger.warning(
                "ServerlessDebouncer Redis write failed (%s); flushing inline", exc
            )
            await flush_cb([event])
            return

        if queued_len < self._max_burst_messages:
            await asyncio.sleep(min(self._debounce_seconds, 5.0))

        try:
            raw_gen = await self._redis.get(gen_key)
            current_gen = (
                raw_gen.decode("utf-8")
                if isinstance(raw_gen, (bytes, bytearray))
                else raw_gen
            )
            if current_gen != my_gen:
                return
            raw_items = await self._redis.lrange(events_key, 0, -1)
            await self._redis.delete(events_key, gen_key)
        except (OSError, RedisError, TimeoutError, TypeError, ValueError) as exc:
            logger.warning(
                "ServerlessDebouncer Redis claim failed (%s); flushing current event",
                exc,
            )
            await flush_cb([event])
            return

        burst: list[IncomingMessageEvent] = []
        for raw in raw_items or []:
            try:
                text = (
                    raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                )
                burst.append(IncomingMessageEvent.model_validate_json(text))
            except (UnicodeDecodeError, ValidationError, ValueError) as exc:
                logger.warning("Skipping malformed buffered burst item: %s", exc)
        if not burst:
            burst = [event]
        await flush_cb(burst)

    async def shutdown(self) -> None:
        """Close the owned Redis client cleanly if constructed internally."""
        if self._redis is not None and self._owns_redis:
            close_fn = getattr(self._redis, "aclose", None) or getattr(
                self._redis, "close", None
            )
            if close_fn is not None:
                res = close_fn()
                if asyncio.iscoroutine(res):
                    await res
            self._redis = None


class PlatformOutboundSender(Protocol):
    """Unified outbound bubble sender implemented by each platform adapter."""

    async def send_reply_parts(
        self,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Send one or more sequential text bubbles to a contact."""
        ...


class OutboundSenderRegistry:
    """Routes outbound reply parts by platform to registered senders.

    Shared by both ``LiveMessagePipeline`` (``DoneEvent`` auto-replies) and
    Telegram Escalation Bot ``Approve`` / ``Edit Reply`` callbacks.
    """

    def __init__(self) -> None:
        """Initialize an empty platform -> sender registry."""
        self._senders: dict[str, PlatformOutboundSender] = {}

    def register(self, platform: str, sender: PlatformOutboundSender) -> None:
        """Register *sender* for normalized *platform*."""
        self._senders[platform.strip().lower()] = sender

    def get(self, platform: str) -> PlatformOutboundSender:
        """Retrieve the registered sender for *platform*.

        Raises:
            UnsupportedPlatformError: If no sender is registered for *platform*.
        """
        norm = platform.strip().lower()
        sender = self._senders.get(norm)
        if sender is None:
            raise UnsupportedPlatformError(
                f"No outbound sender registered for platform {norm!r}"
            )
        return sender

    async def send_reply_parts(
        self,
        platform: str,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Dispatch *parts* using the sender registered for *platform*."""
        sender = self.get(platform)
        return await sender.send_reply_parts(
            workspace_id, account_id, contact_id, parts
        )
