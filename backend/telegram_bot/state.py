"""Injectable escalation state store protocol and default in-memory backend."""

from typing import Literal, Protocol

from pydantic import BaseModel

from .schemas import EscalationActionType

EscalationStatus = Literal["pending", "editing", "resolved"]


class EscalationRecord(BaseModel):
    """Tracked lifecycle state for an escalation alert and its follow-up prompt.

    Attributes:
        escalation_id: Unique escalation identifier.
        workspace_id: Owning workspace or user identifier.
        platform: Source social platform.
        contact_id: External contact identifier.
        contact_name: External contact display name.
        owner_chat_id: Linked Telegram chat ID authorized to act on this alert.
        alert_chat_id: Telegram chat ID where the original alert card was sent.
        alert_message_id: Telegram message ID of the original alert card.
        alert_html_text: Original HTML body stored so edits preserve safe formatting.
        status: Lifecycle stage (``"pending"``, ``"editing"``, or ``"resolved"``).
        resolved_action: Action that resolved the escalation, if resolved.
        custom_reply_text: Custom reply text sent when resolved via ``"edit"``.
        auto_reply_message_id: Message ID of the post-action auto-reply prompt.
        auto_reply_decided: Whether the one-time auto-reply choice was recorded.
        auto_reply_keep: Chosen auto-reply decision once decided.
    """

    escalation_id: str
    workspace_id: str
    platform: str
    contact_id: str
    contact_name: str
    owner_chat_id: int
    alert_chat_id: int
    alert_message_id: int
    alert_html_text: str
    status: EscalationStatus = "pending"
    resolved_action: EscalationActionType | None = None
    custom_reply_text: str | None = None
    auto_reply_message_id: int | None = None
    auto_reply_decided: bool = False
    auto_reply_keep: bool | None = None


class EscalationStateStore(Protocol):
    """Storage interface for escalation idempotency across workers or restarts."""

    async def save(self, record: EscalationRecord) -> None:
        """Persist a newly created escalation record."""
        ...

    async def get(self, escalation_id: str) -> EscalationRecord | None:
        """Fetch an escalation record by ID, or ``None`` if absent."""
        ...

    async def update(self, record: EscalationRecord) -> None:
        """Persist updated fields for an existing escalation record."""
        ...


class InMemoryEscalationStateStore:
    """Default in-memory :class:`EscalationStateStore` for standalone testing."""

    def __init__(self) -> None:
        """Initialize an empty in-memory escalation store."""
        self._records: dict[str, EscalationRecord] = {}

    async def save(self, record: EscalationRecord) -> None:
        """Store a deep copy of *record* keyed by ``escalation_id``."""
        self._records[record.escalation_id] = record.model_copy(deep=True)

    async def get(self, escalation_id: str) -> EscalationRecord | None:
        """Return a deep copy of the stored record, or ``None`` if missing."""
        record = self._records.get(escalation_id)
        return record.model_copy(deep=True) if record is not None else None

    async def update(self, record: EscalationRecord) -> None:
        """Overwrite the stored record with a deep copy of *record*."""
        self._records[record.escalation_id] = record.model_copy(deep=True)
