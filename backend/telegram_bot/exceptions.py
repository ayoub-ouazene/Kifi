"""Exception types raised by the standalone Telegram Escalation Bot."""


class TelegramBotError(Exception):
    """Base exception for all Telegram Escalation Bot failures.

    Args:
        message: Human-readable description of the bot error.
    """


class TelegramBotConfigError(TelegramBotError):
    """Raised when required Telegram bot configuration values are missing or invalid."""


class TelegramDeliveryError(TelegramBotError):
    """Raised when delivering or updating a Telegram bot message fails."""


class InvalidLinkTokenError(TelegramBotError):
    """Raised when a ``/start <token>`` account-linking token is invalid or expired."""


class TelegramWebhookAuthError(TelegramBotError):
    """Raised (HTTP 403) when ``X-Telegram-Bot-Api-Secret-Token`` is missing or invalid."""
