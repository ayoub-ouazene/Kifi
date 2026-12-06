"""Pydantic v2 protocol schemas for the Backend <-> RAG WebSocket bridge."""

from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, TypeAdapter


class InferenceRequest(BaseModel):
    """Outgoing inference payload sent from the FastAPI backend to the RAG server.

    Attributes:
        request_id: Unique UUID identifying this request across multiplexed streams.
        workspace_id: Kifi workspace UUID scoping tenant data.
        persona_id: Target persona UUID used for RAG retrieval and style conditioning.
        contact_id: Optional contact/whitelist identifier for the active conversation.
        mode: Inference mode: ``"playground"``, ``"live_reply"``, or ``"summarize"``.
        conversation_history: Debounced message dicts with ``sender``, ``text``,
            and ``timestamp`` keys.
        metadata: Optional extra context (e.g., platform, language hints, user rules).
    """

    request_id: str = Field(
        default_factory=lambda: str(uuid4()),
        description="Unique request UUID echoed back on every StreamEvent.",
    )
    workspace_id: str = Field(description="Workspace identifier.")
    persona_id: str = Field(description="Persona identifier.")
    contact_id: str | None = Field(default=None, description="Optional contact identifier.")
    mode: Literal["playground", "live_reply", "summarize"] = Field(
        description="Execution mode for the RAG pipeline."
    )
    conversation_history: list[dict[str, Any]] = Field(
        description="Debounced conversation turns containing sender, text, and timestamp."
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional additional request metadata.",
    )


class TokenEvent(BaseModel):
    """Incremental LLM token chunk streamed from the RAG server.

    Attributes:
        type: Discriminator literal ``"token"``.
        request_id: Originating ``InferenceRequest.request_id``.
        chunk: Partial text token chunk.
    """

    type: Literal["token"] = "token"
    request_id: str = Field(description="Matching request UUID.")
    chunk: str = Field(description="Streamed text token chunk.")


class MessagePartEvent(BaseModel):
    """Discrete chat bubble emitted for multi-message Darija/Arabizi replies.

    Attributes:
        type: Discriminator literal ``"message_part"``.
        request_id: Originating ``InferenceRequest.request_id``.
        text: Complete text bubble to send or render.
        part_index: Zero-based bubble order index.
    """

    type: Literal["message_part"] = "message_part"
    request_id: str = Field(description="Matching request UUID.")
    text: str = Field(description="Complete message bubble text.")
    part_index: int = Field(ge=0, description="Zero-based index of the message part.")


class EscalateEvent(BaseModel):
    """Terminal event indicating human-in-the-loop escalation is required.

    Attributes:
        type: Discriminator literal ``"escalate"``.
        request_id: Originating ``InferenceRequest.request_id``.
        reason: Human-readable escalation trigger reason.
        confidence: Retrieval/generation confidence score triggering escalation.
    """

    type: Literal["escalate"] = "escalate"
    request_id: str = Field(description="Matching request UUID.")
    reason: str = Field(description="Reason escalation was triggered.")
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score in [0, 1].")


class ErrorEvent(BaseModel):
    """Terminal error event emitted by the RAG server for a single request.

    Attributes:
        type: Discriminator literal ``"error"``.
        request_id: Originating ``InferenceRequest.request_id``.
        code: Machine-readable error code.
        message: Human-readable error summary.
    """

    type: Literal["error"] = "error"
    request_id: str = Field(description="Matching request UUID.")
    code: str = Field(description="Machine-readable error code.")
    message: str = Field(description="Human-readable error description.")


class DoneEvent(BaseModel):
    """Terminal completion event emitted when inference finishes normally.

    Attributes:
        type: Discriminator literal ``"done"``.
        request_id: Originating ``InferenceRequest.request_id``.
        tokens_used: Total LLM tokens consumed by the request.
        confidence: Optional overall reply confidence score.
    """

    type: Literal["done"] = "done"
    request_id: str = Field(description="Matching request UUID.")
    tokens_used: int = Field(ge=0, description="Total tokens consumed.")
    confidence: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional confidence score in [0, 1].",
    )


StreamEvent = Annotated[
    TokenEvent | MessagePartEvent | EscalateEvent | ErrorEvent | DoneEvent,
    Field(discriminator="type"),
]

STREAM_EVENT_ADAPTER: TypeAdapter[StreamEvent] = TypeAdapter(StreamEvent)
