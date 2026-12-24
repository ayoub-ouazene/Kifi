"""Shared framework-agnostic Telegram webhook transport helpers (aiogram v3).

Reused by both ``backend/telegram_bot/`` (Escalation & Control Bot) and
``backend/live_adapters/telegram_business.py`` (Kifi Auto-Reply Bot) with zero
circular imports.
"""

import hmac
import logging
import re
import time
from typing import Any, Literal, Protocol
from urllib.parse import urlparse

from aiogram import Bot, Dispatcher
from pydantic import BaseModel, Field

from .exceptions import TelegramBotConfigError, TelegramWebhookAuthError

logger = logging.getLogger(__name__)

SECRET_TOKEN_HEADER = "X-Telegram-Bot-Api-Secret-Token"
ALLOWED_WEBHOOK_PORTS: frozenset[int] = frozenset({80, 88, 443, 8443})
_SECRET_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


class TelegramWebhookStatus(BaseModel):
    """Structured snapshot returned by :func:`fetch_webhook_status`."""

    url: str = ""
    pending_update_count: int = 0
    last_error_date: int | None = None
    last_error_message: str | None = None
    max_connections: int | None = None
    allowed_updates: list[str] = Field(default_factory=list)
    has_custom_certificate: bool = False


class TelegramUpdateDedupStore(Protocol):
    """Idempotent deduplication store keyed by ``(bot_name, update_id)``."""

    async def mark_seen_if_new(self, bot_name: str, update_id: int) -> bool:
        """Atomically record ``(bot_name, update_id)``; return ``False`` if seen."""
        ...


class InMemoryTelegramUpdateDedupStore:
    """TTL-backed in-memory :class:`TelegramUpdateDedupStore` for standalone use.

    Stores exact integer ``update_id`` keys (never contiguous ranges) because
    Telegram may jump ``update_id`` values after periods of inactivity.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 86_400.0,
        max_entries: int = 20_000,
    ) -> None:
        """Initialize an empty bounded TTL deduplication map."""
        self._ttl_seconds = max(1.0, ttl_seconds)
        self._max_entries = max(16, max_entries)
        self._seen: dict[tuple[str, int], float] = {}

    def _evict_expired(self, now: float) -> None:
        expired = [k for k, expires_at in self._seen.items() if expires_at <= now]
        for key in expired:
            del self._seen[key]
        while len(self._seen) > self._max_entries:
            oldest_key = next(iter(self._seen))
            del self._seen[oldest_key]

    async def mark_seen_if_new(self, bot_name: str, update_id: int) -> bool:
        """Return ``True`` on first sighting of ``(bot_name, update_id)``."""
        now = time.monotonic()
        self._evict_expired(now)
        key = (bot_name.strip().lower(), int(update_id))
        if key in self._seen:
            return False
        self._seen[key] = now + self._ttl_seconds
        return True


def validate_secret_token_format(
    secret_token: str | None,
    *,
    var_name: str = "TELEGRAM_WEBHOOK_SECRET",
) -> str:
    """Validate Telegram's ``secret_token`` rules without leaking its value.

    Telegram requires 1-256 characters matching ``^[A-Za-z0-9_-]+$`` (which also
    prevents accidentally passing a bot token containing ``:``).

    Raises:
        TelegramBotConfigError: If missing, empty, too long, or invalid chars.
    """
    if secret_token is None or not secret_token:
        raise TelegramBotConfigError(
            f"{var_name} must be configured (1-256 chars matching [A-Za-z0-9_-])"
        )
    if not _SECRET_TOKEN_RE.fullmatch(secret_token):
        raise TelegramBotConfigError(
            f"{var_name} is invalid: must be 1-256 characters containing only "
            "A-Z, a-z, 0-9, '_' or '-' (never reuse a bot token)"
        )
    return secret_token


def validate_webhook_url(
    url: str | None,
    *,
    var_name: str = "TELEGRAM_WEBHOOK_URL",
) -> str:
    """Validate that *url* is HTTPS with a supported Telegram webhook port.

    Raises:
        TelegramBotConfigError: If scheme is not ``https``, host is missing,
            or an explicit port is outside ``{80, 88, 443, 8443}``.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise TelegramBotConfigError(f"{var_name} must be configured")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise TelegramBotConfigError(
            f"{var_name} must be a valid https:// URL with a hostname"
        )
    if parsed.port is not None and parsed.port not in ALLOWED_WEBHOOK_PORTS:
        raise TelegramBotConfigError(
            f"{var_name} port {parsed.port} is unsupported by Telegram "
            f"(allowed: {sorted(ALLOWED_WEBHOOK_PORTS)})"
        )
    return cleaned


def verify_telegram_webhook_secret(
    header_value: str | None,
    expected_secret: str,
) -> None:
    """Verify ``X-Telegram-Bot-Api-Secret-Token`` using constant-time comparison.

    Never logs or includes either the incoming header or expected secret.

    Raises:
        TelegramWebhookAuthError: When header is missing, empty, or mismatched.
    """
    validated_expected = validate_secret_token_format(expected_secret)
    if not header_value:
        raise TelegramWebhookAuthError(f"Missing {SECRET_TOKEN_HEADER} header")
    if not hmac.compare_digest(header_value, validated_expected):
        raise TelegramWebhookAuthError(f"Invalid {SECRET_TOKEN_HEADER} header")


async def register_webhook(
    bot: Bot,
    url: str,
    secret_token: str,
    allowed_updates: list[str],
    *,
    max_connections: int = 40,
    drop_pending_updates: bool = False,
) -> dict[str, Any]:
    """Validate inputs and register a Telegram webhook via ``bot.set_webhook``."""
    safe_url = validate_webhook_url(url)
    safe_secret = validate_secret_token_format(secret_token)
    if not 1 <= max_connections <= 100:
        raise TelegramBotConfigError(
            f"TELEGRAM_WEBHOOK_MAX_CONNECTIONS must be between 1 and 100 (got {max_connections})"
        )
    unique_updates = list(dict.fromkeys(allowed_updates))
    await bot.set_webhook(
        url=safe_url,
        secret_token=safe_secret,
        allowed_updates=unique_updates,
        max_connections=max_connections,
        drop_pending_updates=drop_pending_updates,
    )
    logger.info(
        "Registered Telegram webhook url=%s allowed_updates=%s max_connections=%d drop_pending=%s",
        safe_url,
        unique_updates,
        max_connections,
        drop_pending_updates,
    )
    return {
        "ok": True,
        "url": safe_url,
        "allowed_updates": unique_updates,
        "max_connections": max_connections,
        "drop_pending_updates": drop_pending_updates,
    }


async def remove_webhook(
    bot: Bot,
    *,
    drop_pending_updates: bool = False,
) -> bool:
    """Delete the active Telegram webhook (explicit helper for local polling)."""
    result = await bot.delete_webhook(drop_pending_updates=drop_pending_updates)
    logger.info(
        "Removed Telegram webhook (drop_pending_updates=%s, ok=%s)",
        drop_pending_updates,
        result,
    )
    return bool(result)


async def fetch_webhook_status(bot: Bot) -> TelegramWebhookStatus:
    """Query ``bot.get_webhook_info()`` and return structured webhook status."""
    info = await bot.get_webhook_info()
    raw_err_date = getattr(info, "last_error_date", None)
    if isinstance(raw_err_date, int):
        err_date: int | None = raw_err_date
    elif hasattr(raw_err_date, "timestamp"):
        err_date = int(raw_err_date.timestamp())
    else:
        err_date = None
    return TelegramWebhookStatus(
        url=str(getattr(info, "url", "") or ""),
        pending_update_count=int(getattr(info, "pending_update_count", 0) or 0),
        last_error_date=err_date,
        last_error_message=getattr(info, "last_error_message", None),
        max_connections=getattr(info, "max_connections", None),
        allowed_updates=list(getattr(info, "allowed_updates", None) or []),
        has_custom_certificate=bool(getattr(info, "has_custom_certificate", False)),
    )


class TelegramWebhookHandler:
    """Framework-agnostic webhook ingestion adapter for one ``aiogram`` bot.

    Verifies ``X-Telegram-Bot-Api-Secret-Token``, deduplicates ``update_id``
    values per ``bot_name``, and forwards raw JSON payloads into
    ``dispatcher.feed_raw_update(bot, payload)``.
    """

    def __init__(
        self,
        *,
        bot_name: str,
        bot: Bot,
        dispatcher: Dispatcher,
        secret_token: str,
        allowed_updates: list[str] | None = None,
        dedup_store: TelegramUpdateDedupStore | None = None,
        delete_webhook_on_shutdown: bool = False,
    ) -> None:
        """Validate ``secret_token`` eagerly and wire handler dependencies."""
        self.bot_name = bot_name.strip().lower()
        self._bot = bot
        self._dispatcher = dispatcher
        self._secret_token = validate_secret_token_format(
            secret_token,
            var_name=(
                "TELEGRAM_BUSINESS_WEBHOOK_SECRET"
                if self.bot_name == "business"
                else "TELEGRAM_WEBHOOK_SECRET"
            ),
        )
        self.allowed_updates: list[str] = list(allowed_updates or [])
        self._dedup_store: TelegramUpdateDedupStore = (
            dedup_store
            if dedup_store is not None
            else InMemoryTelegramUpdateDedupStore()
        )
        self.delete_webhook_on_shutdown = bool(delete_webhook_on_shutdown)

    async def handle_raw_update(
        self,
        secret_header: str | None,
        payload: dict[str, Any],
    ) -> Literal["processed", "duplicate"]:
        """Authenticate, deduplicate, and feed one raw Telegram update dict.

        Retry semantics: ``(bot_name, update_id)`` is marked seen **before**
        handler execution so Telegram retries or concurrent ``max_connections``
        deliveries cannot double-send outbound messages. Unexpected handler
        exceptions are logged (without secrets) and re-raised.
        """
        verify_telegram_webhook_secret(secret_header, self._secret_token)

        if not isinstance(payload, dict):
            raise TypeError("Telegram webhook payload must be a JSON object")

        raw_update_id = payload.get("update_id")
        if isinstance(raw_update_id, bool) or not isinstance(raw_update_id, int):
            raise TypeError("Telegram webhook payload missing integer update_id")

        is_new = await self._dedup_store.mark_seen_if_new(self.bot_name, raw_update_id)
        if not is_new:
            logger.info(
                "Duplicate Telegram update dropped bot=%s update_id=%d",
                self.bot_name,
                raw_update_id,
            )
            return "duplicate"

        try:
            await self._dispatcher.feed_raw_update(self._bot, payload)
        except Exception:
            logger.exception(
                "Error processing Telegram webhook update bot=%s update_id=%d",
                self.bot_name,
                raw_update_id,
            )
            raise
        return "processed"

    async def close(self) -> None:
        """Close ``bot.session`` without deleting the webhook unless enabled."""
        if self.delete_webhook_on_shutdown:
            await remove_webhook(self._bot, drop_pending_updates=False)
        session = getattr(self._bot, "session", None)
        if session is not None and not getattr(session, "closed", False):
            await session.close()
