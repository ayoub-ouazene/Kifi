"""Environment-backed configuration helpers for social integrations."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()

DEFAULT_REDDIT_USER_AGENT = "web:kifi-app:v1.0.0 (by /u/kifi_dev)"


def _parse_optional_int(raw_value: str | None) -> int | None:
    """Parse an optional integer environment variable.

    Args:
        raw_value: Raw string value from the environment, or ``None``.

    Returns:
        Parsed integer when ``raw_value`` is non-empty, otherwise ``None``.

    Raises:
        ValueError: If ``raw_value`` is non-empty and not a valid integer.
    """
    if raw_value is None or not raw_value.strip():
        return None
    return int(raw_value.strip())


@dataclass(frozen=True)
class IntegrationsConfig:
    """Optional integration settings loaded from environment variables.

    Attributes:
        telegram_api_id: Telegram API ID from my.telegram.org.
        telegram_api_hash: Telegram API hash from my.telegram.org.
        reddit_client_id: Reddit OAuth2 application client ID.
        reddit_client_secret: Reddit OAuth2 application client secret.
        reddit_redirect_uri: Registered Reddit OAuth2 callback URI.
        reddit_user_agent: Descriptive User-Agent sent with every Reddit request.
    """

    telegram_api_id: int | None = _parse_optional_int(os.getenv("TELEGRAM_API_ID"))
    telegram_api_hash: str | None = os.getenv("TELEGRAM_API_HASH") or None
    reddit_client_id: str | None = os.getenv("REDDIT_CLIENT_ID") or None
    reddit_client_secret: str | None = os.getenv("REDDIT_CLIENT_SECRET") or None
    reddit_redirect_uri: str | None = os.getenv("REDDIT_REDIRECT_URI") or None
    reddit_user_agent: str = os.getenv("REDDIT_USER_AGENT") or DEFAULT_REDDIT_USER_AGENT


settings = IntegrationsConfig()
