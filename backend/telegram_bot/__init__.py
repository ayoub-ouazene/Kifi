"""Public API for the standalone bidirectional Telegram Escalation Bot."""

from .bot import (
    CALLBACK_PREFIX,
    MAX_CALLBACK_DATA_BYTES,
    EditReplyStates,
    OnEscalationActionCallback,
    OnLinkAccountCallback,
    TelegramEscalationBot,
    build_callback_data,
    build_escalation_keyboard,
    format_escalation_alert,
    parse_callback_data,
)
from .config import TelegramBotConfig, settings
from .exceptions import (
    InvalidLinkTokenError,
    TelegramBotConfigError,
    TelegramBotError,
    TelegramDeliveryError,
)
from .schemas import (
    AccountLinkRequest,
    EscalationActionResult,
    EscalationActionType,
    EscalationAlert,
)

__all__ = [
    "CALLBACK_PREFIX",
    "MAX_CALLBACK_DATA_BYTES",
    "AccountLinkRequest",
    "EditReplyStates",
    "EscalationActionResult",
    "EscalationActionType",
    "EscalationAlert",
    "InvalidLinkTokenError",
    "OnEscalationActionCallback",
    "OnLinkAccountCallback",
    "TelegramBotConfig",
    "TelegramBotConfigError",
    "TelegramBotError",
    "TelegramDeliveryError",
    "TelegramEscalationBot",
    "build_callback_data",
    "build_escalation_keyboard",
    "format_escalation_alert",
    "parse_callback_data",
    "settings",
]
