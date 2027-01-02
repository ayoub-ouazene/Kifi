"""Environment-backed configuration helpers for live social adapters."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()

DEFAULT_META_GRAPH_API_VERSION = "v27.0"
DEFAULT_META_IG_GRAPH_BASE_URL = "https://graph.instagram.com"
DEFAULT_META_FB_GRAPH_BASE_URL = "https://graph.facebook.com"
DEFAULT_WHATSAPP_CLOUD_API_BASE_URL = "https://graph.facebook.com"
DEFAULT_LIVE_DEBOUNCE_SECONDS = 3.0
DEFAULT_LIVE_TYPING_DELAY_MIN_S = 0.4
DEFAULT_LIVE_TYPING_DELAY_MAX_S = 1.2
DEFAULT_LIVE_MAX_BURST_MESSAGES = 10


def _parse_float(raw: str | None, default: float) -> float:
    """Parse a float environment variable with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def _parse_int(raw: str | None, default: int) -> int:
    """Parse an integer environment variable with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    """Parse a boolean environment flag with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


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
class LiveAdaptersConfig:
    """Configuration settings for live social connectors and burst pacing.

    Reuses ``META_APP_SECRET`` from the existing OAuth config. Separate from
    the Escalation Bot (``TELEGRAM_BOT_TOKEN``).

    Attributes:
        telegram_business_bot_token: Central Kifi Auto-Reply bot token.
        telegram_business_bot_username: Public username (no ``@``) of Auto-Reply bot.
        telegram_transport: ``"webhook"`` (production default) or ``"polling"``.
        telegram_business_webhook_secret: Dedicated webhook secret for Auto-Reply bot.
        telegram_business_webhook_url: Full HTTPS webhook URL for Auto-Reply bot.
        telegram_webhook_max_connections: Max simultaneous HTTPS connections (1-100).
        telegram_drop_pending_updates: Whether to drop queued updates on ``set_webhook``.
        telegram_delete_webhook_on_shutdown: Keep ``False`` in prod across restarts.
        escalation_bot_username: Public username (no ``@``) of the separate
            Escalation Bot, used only for ``/help`` cross-reference copy.
        public_base_url: Public HTTPS base URL (e.g., ngrok or production domain).
        meta_messenger_webhook_url: Full URL for Messenger webhook panel.
        meta_instagram_webhook_url: Full URL for Instagram webhook panel.
        meta_whatsapp_webhook_url: Full URL for WhatsApp webhook panel.
        meta_webhook_verify_token: Shared secret checked on Meta GET challenge.
        meta_messenger_verify_token: Optional override for Messenger GET challenge.
        meta_instagram_verify_token: Optional override for Instagram GET challenge.
        meta_whatsapp_verify_token: Optional override for WhatsApp GET challenge.
        meta_app_id: Meta Business App ID for channel OAuth and asset APIs.
        meta_app_secret: Meta app secret used for ``X-Hub-Signature-256`` HMAC.
        meta_channel_redirect_uri: Dedicated OAuth redirect URI for connecting
            Meta messaging channels (must NEVER point to ``/webhooks/meta/*``).
        meta_ig_app_id: Optional Instagram-specific App ID if standalone IG
            Login uses a child app ID (falls back to ``META_APP_ID``).
        meta_ig_app_secret: Optional Instagram-specific App Secret for standalone
            IG Login (falls back to ``META_APP_SECRET``).
        meta_ig_unified_login_config_id: Facebook Login for Business
            ``config_id`` for Instagram Unified Login, when configured.
        meta_whatsapp_embedded_signup_config_id: Facebook Login for Business
            ``config_id`` for WhatsApp Embedded Signup, when configured.
        meta_graph_api_version: Graph API version prefix (default ``"v27.0"``).
        meta_ig_graph_base_url: Base URL for Instagram Login API (no trailing slash).
        meta_fb_graph_base_url: Base URL for Messenger / Page-linked IG Graph API.
        whatsapp_cloud_api_base_url: Base URL for WhatsApp Cloud API.
        whatsapp_test_phone_number_id: Optional local test phone number ID.
        whatsapp_test_access_token: Optional local test Cloud API access token.
        live_debounce_seconds: Sliding debounce window in seconds.
        live_typing_delay_min_s: Minimum inter-bubble pacing delay in seconds.
        live_typing_delay_max_s: Maximum inter-bubble pacing delay in seconds.
        live_max_burst_messages: Maximum messages merged in one burst window.
    """

    telegram_business_bot_token: str | None = (
        os.getenv("TELEGRAM_BUSINESS_BOT_TOKEN", "").strip() or None
    )
    telegram_business_bot_username: str | None = (
        os.getenv("TELEGRAM_BUSINESS_BOT_USERNAME", "").strip().lstrip("@") or None
    )
    telegram_transport: str = (
        os.getenv("TELEGRAM_TRANSPORT", "webhook").strip().lower() or "webhook"
    )
    telegram_business_webhook_secret: str | None = (
        os.getenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", "").strip() or None
    )
    telegram_business_webhook_url: str | None = _derive_webhook_url(
        os.getenv("TELEGRAM_BUSINESS_WEBHOOK_URL"),
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None,
        "/webhooks/telegram/business",
    )
    telegram_webhook_max_connections: int = _parse_int(
        os.getenv("TELEGRAM_WEBHOOK_MAX_CONNECTIONS"), 40
    )
    telegram_drop_pending_updates: bool = _parse_bool(
        os.getenv("TELEGRAM_DROP_PENDING_UPDATES"), False
    )
    telegram_delete_webhook_on_shutdown: bool = _parse_bool(
        os.getenv("TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN"), False
    )
    escalation_bot_username: str | None = (
        os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None
    )
    public_base_url: str | None = (
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None
    )
    meta_messenger_webhook_url: str | None = _derive_webhook_url(
        os.getenv("META_MESSENGER_WEBHOOK_URL"),
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None,
        "/webhooks/meta/messenger",
    )
    meta_instagram_webhook_url: str | None = _derive_webhook_url(
        os.getenv("META_INSTAGRAM_WEBHOOK_URL"),
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None,
        "/webhooks/meta/instagram",
    )
    meta_whatsapp_webhook_url: str | None = _derive_webhook_url(
        os.getenv("META_WHATSAPP_WEBHOOK_URL"),
        os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/") or None,
        "/webhooks/meta/whatsapp",
    )
    meta_webhook_verify_token: str | None = (
        os.getenv("META_WEBHOOK_VERIFY_TOKEN", "").strip() or None
    )
    meta_messenger_verify_token: str | None = (
        os.getenv("META_MESSENGER_VERIFY_TOKEN", "").strip() or None
    )
    meta_instagram_verify_token: str | None = (
        os.getenv("META_INSTAGRAM_VERIFY_TOKEN", "").strip() or None
    )
    meta_whatsapp_verify_token: str | None = (
        os.getenv("META_WHATSAPP_VERIFY_TOKEN", "").strip() or None
    )
    meta_app_id: str | None = os.getenv("META_APP_ID", "").strip() or None
    meta_app_secret: str | None = os.getenv("META_APP_SECRET", "").strip() or None
    meta_channel_redirect_uri: str | None = (
        os.getenv("META_CHANNEL_REDIRECT_URI", "").strip() or None
    )
    meta_ig_app_id: str | None = os.getenv("META_IG_APP_ID", "").strip() or None
    meta_ig_app_secret: str | None = (
        os.getenv("META_IG_APP_SECRET", "").strip() or None
    )
    meta_ig_unified_login_config_id: str | None = (
        os.getenv("META_IG_UNIFIED_LOGIN_CONFIG_ID", "").strip() or None
    )
    meta_whatsapp_embedded_signup_config_id: str | None = (
        os.getenv("META_WHATSAPP_EMBEDDED_SIGNUP_CONFIG_ID", "").strip() or None
    )
    meta_graph_api_version: str = (
        os.getenv("META_GRAPH_API_VERSION", "").strip()
        or DEFAULT_META_GRAPH_API_VERSION
    )
    meta_ig_graph_base_url: str = (
        os.getenv("META_IG_GRAPH_BASE_URL", "").strip().rstrip("/")
        or DEFAULT_META_IG_GRAPH_BASE_URL
    )
    meta_fb_graph_base_url: str = (
        os.getenv("META_FB_GRAPH_BASE_URL", "").strip().rstrip("/")
        or DEFAULT_META_FB_GRAPH_BASE_URL
    )
    whatsapp_cloud_api_base_url: str = (
        os.getenv("WHATSAPP_CLOUD_API_BASE_URL", "").strip().rstrip("/")
        or os.getenv("META_FB_GRAPH_BASE_URL", "").strip().rstrip("/")
        or DEFAULT_WHATSAPP_CLOUD_API_BASE_URL
    )
    whatsapp_test_phone_number_id: str | None = (
        os.getenv("WHATSAPP_TEST_PHONE_NUMBER_ID", "").strip() or None
    )
    whatsapp_test_access_token: str | None = (
        os.getenv("WHATSAPP_TEST_ACCESS_TOKEN", "").strip() or None
    )
    live_debounce_seconds: float = _parse_float(
        os.getenv("LIVE_DEBOUNCE_SECONDS"), DEFAULT_LIVE_DEBOUNCE_SECONDS
    )
    live_typing_delay_min_s: float = _parse_float(
        os.getenv("LIVE_TYPING_DELAY_MIN_S"), DEFAULT_LIVE_TYPING_DELAY_MIN_S
    )
    live_typing_delay_max_s: float = _parse_float(
        os.getenv("LIVE_TYPING_DELAY_MAX_S"), DEFAULT_LIVE_TYPING_DELAY_MAX_S
    )
    live_max_burst_messages: int = _parse_int(
        os.getenv("LIVE_MAX_BURST_MESSAGES"), DEFAULT_LIVE_MAX_BURST_MESSAGES
    )

    def get_verify_token(self, platform: str | None = None) -> str | None:
        """Return the per-product verify token override or shared fallback."""
        norm = (platform or "").strip().lower()
        overrides = {
            "messenger": self.meta_messenger_verify_token,
            "instagram": self.meta_instagram_verify_token,
            "whatsapp": self.meta_whatsapp_verify_token,
        }
        return overrides.get(norm) or self.meta_webhook_verify_token

    def __post_init__(self) -> None:
        """Validate Graph API version, URLs, and numeric pacing bounds."""
        if not self.meta_graph_api_version.startswith("v"):
            raise ValueError(
                f"META_GRAPH_API_VERSION must start with 'v': {self.meta_graph_api_version!r}"
            )
        if not self.meta_ig_graph_base_url.startswith("https://"):
            raise ValueError("META_IG_GRAPH_BASE_URL must start with 'https://'")
        if not self.meta_fb_graph_base_url.startswith("https://"):
            raise ValueError("META_FB_GRAPH_BASE_URL must start with 'https://'")
        if not self.whatsapp_cloud_api_base_url.startswith("https://"):
            raise ValueError("WHATSAPP_CLOUD_API_BASE_URL must start with 'https://'")
        if self.public_base_url and not self.public_base_url.startswith(
            ("http://", "https://")
        ):
            raise ValueError("PUBLIC_BASE_URL must start with 'http://' or 'https://'")
        if self.meta_channel_redirect_uri:
            if not self.meta_channel_redirect_uri.startswith(("http://", "https://")):
                raise ValueError(
                    "META_CHANNEL_REDIRECT_URI must start with 'http://' or 'https://'"
                )
            if "/webhooks/meta/" in self.meta_channel_redirect_uri:
                raise ValueError(
                    "META_CHANNEL_REDIRECT_URI must never reuse /webhooks/meta/* endpoints"
                )
        if self.live_debounce_seconds < 0:
            raise ValueError("LIVE_DEBOUNCE_SECONDS must be >= 0")
        if self.live_typing_delay_min_s < 0 or self.live_typing_delay_max_s < 0:
            raise ValueError("LIVE_TYPING_DELAY_* must be >= 0")
        if self.live_typing_delay_min_s > self.live_typing_delay_max_s:
            raise ValueError(
                "LIVE_TYPING_DELAY_MIN_S must be <= LIVE_TYPING_DELAY_MAX_S"
            )
        if self.live_max_burst_messages < 1:
            raise ValueError("LIVE_MAX_BURST_MESSAGES must be >= 1")


settings = LiveAdaptersConfig()
