"""Pydantic schemas for the Developer Inference ``generate-reply`` API."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class IncomingMessageTurn(BaseModel):
    """Structured incoming message turn supplied to ``generate-reply``.

    Attributes:
        sender: Display name or identifier of the message sender.
        text: Message text content.
        timestamp: Optional ISO-8601 string or datetime when the message was sent.
    """

    sender: str = Field(
        default="contact",
        min_length=1,
        max_length=255,
        description="Sender display name or handle.",
    )
    text: str = Field(
        min_length=1,
        max_length=4000,
        description="Non-empty message text.",
    )
    timestamp: datetime | str | None = Field(
        default=None,
        description="Optional ISO-8601 timestamp for 120s burst debouncing.",
    )


MAX_REPLY_MESSAGES = 50
"""Most turns a ``live_reply`` / ``playground`` request may carry."""
MAX_SUMMARIZE_MESSAGES = 1000
"""Most turns a ``summarize`` request may carry (a backlog of unread group messages)."""


class GenerateReplyRequest(BaseModel):
    """Request body for ``POST /api/v1/agents/{persona_id}/generate-reply``.

    Accepts either a single ``message`` string or an array of ``messages``
    (strings or structured :class:`IncomingMessageTurn` objects).
    """

    message: str | None = Field(
        default=None,
        min_length=1,
        max_length=4000,
        description="Single incoming message string.",
    )
    messages: list[str | IncomingMessageTurn] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SUMMARIZE_MESSAGES,
        description=(
            "Array of incoming messages or conversation turns: at most "
            f"{MAX_REPLY_MESSAGES} to reply to, or {MAX_SUMMARIZE_MESSAGES} with mode='summarize'."
        ),
    )
    contact_id: str | None = Field(
        default=None,
        max_length=255,
        description="Optional external contact or thread identifier.",
    )
    sender_name: str = Field(
        default="contact",
        min_length=1,
        max_length=255,
        description="Default sender name when raw string messages are passed.",
    )
    mode: Literal["live_reply", "playground", "summarize"] = Field(
        default="live_reply",
        description="Execution mode forwarded to the RAG inference server.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional extra context (e.g., platform or caller hints).",
    )

    @model_validator(mode="after")
    def _validate_non_empty_input(self) -> "GenerateReplyRequest":
        """Ensure at least one non-blank incoming message was provided."""
        has_single = bool(self.message and self.message.strip())
        has_list = False
        if self.messages:
            for item in self.messages:
                text = item if isinstance(item, str) else item.text
                if text and text.strip():
                    has_list = True
                    break

        if not has_single and not has_list:
            raise ValueError(
                "Provide a non-empty 'message' or at least one item in 'messages'"
            )
        if (
            self.mode != "summarize"
            and self.messages
            and len(self.messages) > MAX_REPLY_MESSAGES
        ):
            raise ValueError(
                f"At most {MAX_REPLY_MESSAGES} messages per reply request; "
                f"use mode='summarize' for up to {MAX_SUMMARIZE_MESSAGES}"
            )
        return self


class GenerateReplyResponse(BaseModel):
    """Structured JSON reply returned by ``POST /api/v1/agents/{persona_id}/generate-reply``."""

    persona_id: uuid.UUID = Field(description="Target persona UUID.")
    request_id: str = Field(description="Unique request UUID tracked across RAG WS.")
    confidence_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Overall confidence score reported by the RAG engine.",
    )
    escalated: bool = Field(
        default=False,
        description="Whether human-in-the-loop escalation was triggered.",
    )
    escalation_reason: str | None = Field(
        default=None,
        description="Human-readable escalation reason when ``escalated`` is True.",
    )
    messages_to_send: list[str] = Field(
        default_factory=list,
        description="Reply text split into natural texting burst chunks.",
    )
    tokens_used: int = Field(
        default=0,
        ge=0,
        description="Total LLM tokens consumed by the RAG engine.",
    )
