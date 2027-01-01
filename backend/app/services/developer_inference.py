"""Developer inference service: payload validation, debouncing, and RAG execution."""

import hashlib
import hmac
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.schemas.agents import (
    GenerateReplyRequest,
    GenerateReplyResponse,
    IncomingMessageTurn,
)
from app.services.security import (
    TokenValidationError,
    decode_access_token_payload,
)
from app.services.state_store import StateStore
from app.services.token_blacklist import is_access_token_revoked
from app.services.user_service import get_user_by_id
from db.models import Persona, PersonaStatus
from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    RAGBridgeConfigError,
    RAGBridgeConnectionError,
    RAGBridgeProtocolError,
    RAGBridgeTimeoutError,
    RAGWebSocketBridge,
    TokenEvent,
)

DEBOUNCE_WINDOW_MS = 120_000


class DeveloperInferenceError(Exception):
    """Base exception for developer inference service failures."""


class AgentAuthError(DeveloperInferenceError):
    """Raised when Developer API key or JWT authentication fails."""


class AgentForbiddenError(DeveloperInferenceError):
    """Raised when the caller does not own the requested persona or it is inactive."""


class AgentNotFoundError(DeveloperInferenceError):
    """Raised when the requested persona does not exist."""


class AgentNotReadyError(DeveloperInferenceError):
    """Raised when the persona has not finished indexing (status != ready)."""


class AgentQuotaExceededError(DeveloperInferenceError):
    """Raised when a persona's configured spending limit has been reached."""


class AgentUpstreamError(DeveloperInferenceError):
    """Raised when the RAG WebSocket server returns an error or invalid protocol frame."""

    def __init__(self, message: str, *, code: str = "RAG_UPSTREAM_ERROR") -> None:
        """Initialize an upstream inference error with a machine-readable code."""
        super().__init__(message)
        self.code = code


class AgentUnavailableError(DeveloperInferenceError):
    """Raised when the RAG WebSocket bridge cannot connect or is unconfigured."""


class AgentTimeoutError(DeveloperInferenceError):
    """Raised when the RAG WebSocket inference request exceeds its timeout."""


def _parse_timestamp_ms(raw_ts: datetime | str | None) -> tuple[int | None, str]:
    """Convert an optional timestamp into ``(epoch_ms, iso_str)``."""
    if raw_ts is None:
        return None, datetime.now(UTC).isoformat()
    if isinstance(raw_ts, datetime):
        dt = raw_ts if raw_ts.tzinfo is not None else raw_ts.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000), dt.isoformat()

    cleaned = raw_ts.strip()
    if not cleaned:
        return None, datetime.now(UTC).isoformat()
    try:
        normalized = cleaned.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000), dt.isoformat()
    except ValueError:
        return None, cleaned


def normalize_and_debounce_turns(
    payload: GenerateReplyRequest,
) -> list[dict[str, Any]]:
    """Normalize incoming messages and debounce consecutive same-sender bursts (120s).

    Args:
        payload: Validated ``GenerateReplyRequest`` containing ``message`` and/or
            ``messages``.

    Returns:
        List of normalized, debounced turn dicts (``sender``, ``text``,
        ``timestamp``) ready for :class:`~rag_bridge.schemas.InferenceRequest`.
    """
    raw_items: list[IncomingMessageTurn] = []
    if payload.message and payload.message.strip():
        raw_items.append(
            IncomingMessageTurn(
                sender=payload.sender_name,
                text=payload.message.strip(),
            )
        )
    if payload.messages:
        for item in payload.messages:
            if isinstance(item, str):
                stripped = item.strip()
                if stripped:
                    raw_items.append(
                        IncomingMessageTurn(sender=payload.sender_name, text=stripped)
                    )
            else:
                stripped = item.text.strip()
                if stripped:
                    raw_items.append(
                        IncomingMessageTurn(
                            sender=item.sender.strip(),
                            text=stripped,
                            timestamp=item.timestamp,
                        )
                    )

    debounced: list[dict[str, Any]] = []
    last_ts_ms: int | None = None

    for turn in raw_items:
        ts_ms, ts_iso = _parse_timestamp_ms(turn.timestamp)
        if not debounced:
            debounced.append(
                {"sender": turn.sender, "text": turn.text, "timestamp": ts_iso}
            )
            last_ts_ms = ts_ms
            continue

        prev = debounced[-1]
        same_sender = prev["sender"] == turn.sender
        within_window = (
            ts_ms is None
            or last_ts_ms is None
            or abs(ts_ms - last_ts_ms) <= DEBOUNCE_WINDOW_MS
        )

        if same_sender and within_window:
            prev["text"] = f"{prev['text']}\n{turn.text}"
            if ts_ms is not None:
                prev["timestamp"] = ts_iso
                last_ts_ms = ts_ms
        else:
            debounced.append(
                {"sender": turn.sender, "text": turn.text, "timestamp": ts_iso}
            )
            last_ts_ms = ts_ms

    return debounced


# Caller metadata is forwarded to the RAG server, so it must never carry
# identity, scope or instructions: tenant ids always come from the persona row.
RESERVED_METADATA_KEYS = frozenset(
    {
        "user_id", "persona_id", "contact_id", "tenant", "tenant_id", "scope", "owner", "owner_id",
        "system", "system_prompt", "prompt", "instructions", "instruction", "rules", "behavioral_rules",
        "persona", "role", "messages", "history", "conversation_history", "examples", "context",
    }
)  # fmt: skip
_METADATA_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_METADATA_KEYS = 20
MAX_METADATA_VALUE_CHARS = 200


def sanitize_request_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Keep only harmless caller hints (``platform``, ``script``, ``channel``…).

    Drops reserved keys (tenant ids, prompts, rules, history), keys that are
    not short ``snake_case`` names, and values that are not short strings,
    numbers or booleans. At most :data:`MAX_METADATA_KEYS` keys are kept.
    """
    clean: dict[str, Any] = {}
    for key, value in metadata.items():
        if len(clean) >= MAX_METADATA_KEYS:
            break
        if (
            not isinstance(key, str)
            or not _METADATA_KEY_RE.match(key)
            or key in RESERVED_METADATA_KEYS
        ):
            continue
        if (
            isinstance(value, bool | int | float)
            or isinstance(value, str)
            and len(value) <= MAX_METADATA_VALUE_CHARS
        ):
            clean[key] = value
    return clean


def split_reply_into_bursts(text: str) -> list[str]:
    """Split a streamed reply into natural texting bubbles when parts are absent.

    Args:
        text: Accumulated reply string assembled from ``TokenEvent`` chunks.

    Returns:
        Non-empty list of trimmed texting bubbles, or ``[]`` when blank.
    """
    cleaned = text.strip()
    if not cleaned:
        return []

    if "\n\n" in cleaned:
        chunks = [part.strip() for part in cleaned.split("\n\n") if part.strip()]
        if chunks:
            return chunks

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    return lines or [cleaned]


async def authorize_persona_access(
    *,
    session: AsyncSession,
    persona_id: uuid.UUID,
    settings: Settings,
    api_key: str | None = None,
    jwt_token: str | None = None,
    state_store: StateStore | None = None,
) -> Persona:
    """Authenticate caller (Developer API key or JWT) and validate persona state.

    Supports both ``X-API-Key`` (SHA-256 matched against ``Persona.api_key_hash``)
    and JWT ``Bearer``/cookie authentication (verifying ``Persona.user_id``).

    Args:
        session: Active async SQLAlchemy session.
        persona_id: Target persona UUID.
        settings: Application settings containing JWT verification config.
        api_key: Optional Developer API key from ``X-API-Key`` header.
        jwt_token: Optional JWT access token from ``Authorization`` or cookie.
        state_store: Shared state store used to reject blacklisted JWT tokens.

    Returns:
        Validated, active, ready :class:`~db.models.Persona`.

    Raises:
        AgentAuthError: If credentials are missing, invalid, expired, or revoked.
        AgentNotFoundError: If the persona does not exist (JWT path).
        AgentForbiddenError: If caller does not own the persona or it/user is inactive.
        AgentNotReadyError: If ``persona.status != PersonaStatus.ready``.
        AgentQuotaExceededError: If ``persona.limit_balance > 0`` is exhausted.
    """
    if not api_key and not jwt_token:
        raise AgentAuthError("Missing authentication token or X-API-Key")

    persona = await session.get(Persona, persona_id)

    if api_key:
        if persona is None or not persona.api_key_hash:
            raise AgentAuthError("Invalid developer API key")
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(digest, persona.api_key_hash):
            raise AgentAuthError("Invalid developer API key")
        owner = await get_user_by_id(session, persona.user_id)
        if owner is None or not owner.is_active:
            raise AgentForbiddenError("Persona owner account is inactive")
    else:
        assert jwt_token is not None
        try:
            decoded = decode_access_token_payload(jwt_token, settings)
        except TokenValidationError as exc:
            raise AgentAuthError(str(exc)) from exc

        if state_store is not None and await is_access_token_revoked(
            state_store,
            jwt_token,
            settings,
            decoded=decoded,
        ):
            raise AgentAuthError("Authentication token has been revoked")

        user_id = decoded.user_id
        user = await get_user_by_id(session, user_id)
        if user is None or not user.is_active:
            raise AgentAuthError("Invalid or inactive user account")
        if persona is None:
            raise AgentNotFoundError(f"Persona {persona_id} was not found")
        if persona.user_id != user.id:
            raise AgentForbiddenError("You do not have access to this persona")

    if not persona.is_active:
        raise AgentForbiddenError("Persona is inactive")
    if persona.status != PersonaStatus.ready:
        raise AgentNotReadyError(
            f"Persona is not ready for inference (status={persona.status.value})"
        )
    if persona.limit_balance > 0 and persona.consumption >= persona.limit_balance:
        raise AgentQuotaExceededError("Persona usage limit has been reached")

    return persona


async def generate_agent_reply(
    *,
    persona: Persona,
    payload: GenerateReplyRequest,
    bridge: RAGWebSocketBridge,
    timeout: float = 30.0,
) -> GenerateReplyResponse:
    """Validate/debounce payload, execute RAG streaming over WebSocket, and return bursts.

    Args:
        persona: Validated, ready :class:`~db.models.Persona`.
        payload: Incoming developer ``generate-reply`` request payload.
        bridge: Connected (or auto-connecting) :class:`RAGWebSocketBridge`.
        timeout: Maximum seconds to wait for the RAG stream.

    Returns:
        Structured :class:`GenerateReplyResponse` containing ``messages_to_send``,
        ``confidence_score``, escalation state, and ``tokens_used``.

    Raises:
        AgentTimeoutError: If the RAG WebSocket request times out.
        AgentUnavailableError: If the RAG bridge is unconfigured or offline.
        AgentUpstreamError: If the RAG server emits an ``ErrorEvent`` or invalid frame.
    """
    turns = normalize_and_debounce_turns(payload)
    metadata = sanitize_request_metadata(dict(payload.metadata))
    metadata.setdefault("channel", "developer_api")

    req = InferenceRequest(
        user_id=str(persona.user_id),
        persona_id=str(persona.id),
        contact_id=payload.contact_id,
        mode=payload.mode,
        conversation_history=turns,
        metadata=metadata,
    )

    parts: list[MessagePartEvent] = []
    token_chunks: list[str] = []

    try:
        async for event in bridge.stream_inference(req, timeout=timeout):
            if isinstance(event, TokenEvent):
                token_chunks.append(event.chunk)
            elif isinstance(event, MessagePartEvent):
                parts.append(event)
            elif isinstance(event, EscalateEvent):
                return GenerateReplyResponse(
                    persona_id=persona.id,
                    request_id=req.request_id,
                    confidence_score=event.confidence,
                    escalated=True,
                    escalation_reason=event.reason,
                    messages_to_send=[],
                    tokens_used=0,
                )
            elif isinstance(event, ErrorEvent):
                raise AgentUpstreamError(
                    f"RAG inference error [{event.code}]: {event.message}",
                    code=event.code,
                )
            elif isinstance(event, DoneEvent):
                parts.sort(key=lambda part: part.part_index)
                messages_to_send = [
                    part.text.strip() for part in parts if part.text.strip()
                ]
                if not messages_to_send:
                    messages_to_send = split_reply_into_bursts("".join(token_chunks))
                return GenerateReplyResponse(
                    persona_id=persona.id,
                    request_id=req.request_id,
                    confidence_score=event.confidence,
                    escalated=False,
                    escalation_reason=None,
                    messages_to_send=messages_to_send,
                    tokens_used=event.tokens_used,
                )
    except RAGBridgeTimeoutError as exc:
        raise AgentTimeoutError(str(exc)) from exc
    except (RAGBridgeConfigError, RAGBridgeConnectionError) as exc:
        raise AgentUnavailableError(str(exc)) from exc
    except RAGBridgeProtocolError as exc:
        raise AgentUpstreamError(str(exc), code="RAG_PROTOCOL_ERROR") from exc

    raise AgentUpstreamError(
        "RAG inference stream ended without a terminal event",
        code="INCOMPLETE_STREAM",
    )
