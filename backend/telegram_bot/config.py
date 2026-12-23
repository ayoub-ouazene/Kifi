"""Environment-backed configuration helpers for the Telegram Escalation Bot."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()


@dataclass(frozen=True)
class TelegramBotConfig:
    """Configuration settings for the bidirectional Telegram Escalation Bot.

    Attributes:
        bot_token: Bot API token issued by ``@BotFather``.
        bot_username: Public bot username (without leading ``@``) for deep links.
    """

    bot_token: str | None = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None
    bot_username: str | None = (
        os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None
    )


settings = TelegramBotConfig()
