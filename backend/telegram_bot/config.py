"""Environment-backed configuration helpers for the Telegram Escalation Bot."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    """Parse a boolean environment flag with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, default: int) -> int:
    """Parse an integer environment variable with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _derive_webhook_url(
    explicit: str | None, public_base_url: str | None, path: str
) -> str | None:
    """Return explicit webhook URL if set, else derive from ``PUBLIC_BASE_URL``."""
    cleaned = (explicit or "").strip()
    if cleaned:
        return cleaned
    if public_base_url:
        return f"{public_base_url.rstrip('/')}{path}"
    return None


@dataclass(frozen=True)
class TelegramBotConfig:
    """Configuration settings for the bidirectional Telegram Escalation Bot.

    Attributes:
        bot_token: Bot API token issued by ``@BotFather``.
        bot_username: Public bot username (without leading ``@``) for deep links.
        transport: ``"webhook"`` (production default) or ``"polling"`` (local CLI).
        webhook_secret: ``X-Telegram-Bot-Api-Secret-Token`` expected on webhooks.
        webhook_url: Full HTTPS webhook URL (or derived from ``PUBLIC_BASE_URL``).
        webhook_max_connections: Max simultaneous HTTPS connections (1-100).
        drop_pending_updates: Whether to drop queued updates on ``set_webhook``.
        delete_webhook_on_shutdown: Keep ``False`` in prod across restarts/deploys.
    """

    bot_token: str | None = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None
    bot_username: str | None = (
        os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None
    )
    transport: str = (
        os.getenv("TELEGRAM_TRANSPORT", "webhook").strip().lower() or "webhook"
    )
    webhook_secret: str | None = (
        os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip() or None
    )
    webhook_url: str | None = _derive_webhook_url(
        os.getenv("TELEGRAM_ESCALATION_WEBHOOK_URL"),
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None,
        "/webhooks/telegram/escalation",
    )
    webhook_max_connections: int = _parse_int(
        os.getenv("TELEGRAM_WEBHOOK_MAX_CONNECTIONS"), 40
    )
    drop_pending_updates: bool = _parse_bool(
        os.getenv("TELEGRAM_DROP_PENDING_UPDATES"), False
    )
    delete_webhook_on_shutdown: bool = _parse_bool(
        os.getenv("TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN"), False
    )


settings = TelegramBotConfig()
