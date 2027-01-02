"""Meta (Messenger, Instagram, WhatsApp) webhook verification, parsing, and Graph sender."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import random
import secrets
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from .config import settings
from .exceptions import (
    MessagingWindowExpiredError,
    PlatformDeliveryError,
    RateLimitedError,
    WebhookSignatureError,
    WebhookVerificationError,
)
from .interfaces import AccountResolver
from .schemas import (
    IncomingMessageEvent,
    MetaDataDeletionResponse,
    MetaSignedRequestPayload,
    MetaWebhookPlatform,
    OutgoingReplyResult,
)
from .whatsapp import parse_whatsapp_webhook_payload

logger = logging.getLogger(__name__)

_VALID_META_WEBHOOK_PLATFORMS: set[str] = {"messenger", "instagram", "whatsapp"}

_WINDOW_EXPIRED_CODES: set[int] = {10, 551, 2018278}
_WINDOW_EXPIRED_SUBCODES: set[int] = {2018278, 2534022}
_BUSINESS_AGENT_OWNERSHIP_SUBCODE = 2534037
_INSTAGRAM_MAX_UTF8_BYTES = 1000
_WINDOW_EXPIRED_PHRASES: tuple[str, ...] = (
    "outside the allowed window",
    "24-hour",
    "24 hours",
    "messaging window",
    "cannot send message to this user",
)


def split_utf8_bytes(
    text: str, max_bytes: int = _INSTAGRAM_MAX_UTF8_BYTES
) -> list[str]:
    """Split *text* safely into chunks strictly ``<= max_bytes`` UTF-8 bytes.

    Prefers splitting on whitespace boundaries for readable Darija/Arabic text
    and falls back to character boundaries if a single token exceeds *max_bytes*.
    """
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned.encode("utf-8")) <= max_bytes:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while remaining:
        encoded = remaining.encode("utf-8")
        if len(encoded) <= max_bytes:
            chunks.append(remaining)
            break

        # Find the longest prefix <= max_bytes on a valid UTF-8 boundary.
        prefix = encoded[:max_bytes].decode("utf-8", errors="ignore")
        split_at = -1
        for sep in ("\n\n", "\n", " "):
            idx = prefix.rfind(sep)
            if idx > 0:
                split_at = idx
                break
        if split_at > 0:
            part = remaining[:split_at].strip()
            remaining = remaining[split_at:].strip()
        else:
            part = prefix
            remaining = remaining[len(prefix) :].lstrip()
        if part:
            chunks.append(part)
    return chunks


def verify_webhook_challenge(
    mode: str | None,
    verify_token: str | None,
    challenge: str | None,
    *,
    expected_token: str | None = None,
) -> str:
    """Validate Meta's ``GET`` webhook subscription challenge.

    Args:
        mode: ``hub.mode`` query parameter (must equal ``"subscribe"``).
        verify_token: ``hub.verify_token`` query parameter from Meta.
        challenge: ``hub.challenge`` string to echo back on success.
        expected_token: Optional explicit token (defaults to
            ``META_WEBHOOK_VERIFY_TOKEN`` from settings).

    Returns:
        The ``challenge`` string when verification succeeds.

    Raises:
        WebhookVerificationError: If mode, token, or challenge is missing/invalid.
    """
    resolved_expected = (
        expected_token
        if expected_token is not None
        else settings.meta_webhook_verify_token
    )
    if not resolved_expected:
        raise WebhookVerificationError(
            "META_WEBHOOK_VERIFY_TOKEN is not configured on the server"
        )
    if mode != "subscribe":
        raise WebhookVerificationError(
            f"Unsupported webhook hub.mode: {mode!r} (expected 'subscribe')"
        )
    if not verify_token or not hmac.compare_digest(verify_token, resolved_expected):
        raise WebhookVerificationError("Invalid webhook hub.verify_token")
    if not challenge:
        raise WebhookVerificationError("Missing webhook hub.challenge")
    return challenge


def verify_meta_webhook_challenge(
    platform: MetaWebhookPlatform,
    mode: str | None,
    verify_token: str | None,
    challenge: str | None,
    *,
    expected_token: str | None = None,
) -> str:
    """Verify Meta ``GET`` challenge for Messenger, Instagram, or WhatsApp.

    Uses per-product override (``META_MESSENGER_VERIFY_TOKEN``,
    ``META_INSTAGRAM_VERIFY_TOKEN``, ``META_WHATSAPP_VERIFY_TOKEN``) when set,
    falling back to shared ``META_WEBHOOK_VERIFY_TOKEN``.
    """
    norm_platform = str(platform).strip().lower()
    if norm_platform not in _VALID_META_WEBHOOK_PLATFORMS:
        raise WebhookVerificationError(
            f"Unsupported Meta webhook platform: {platform!r}"
        )
    resolved_expected = (
        expected_token
        if expected_token is not None
        else settings.get_verify_token(norm_platform)
    )
    return verify_webhook_challenge(
        mode,
        verify_token,
        challenge,
        expected_token=resolved_expected,
    )


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> None:
    """Verify Meta's ``X-Hub-Signature-256`` HMAC-SHA256 against exact raw bytes.

    Args:
        raw_body: Exact unmodified HTTP request body bytes (do NOT re-serialize JSON).
        signature_header: Value of the ``X-Hub-Signature-256`` request header.
        app_secret: Meta application secret (``META_APP_SECRET``).

    Raises:
        WebhookSignatureError: If header, secret, format, or HMAC digest is invalid.
    """
    if not app_secret or not app_secret.strip():
        raise WebhookSignatureError("META_APP_SECRET is not configured on the server")
    if not signature_header or not signature_header.startswith("sha256="):
        raise WebhookSignatureError("Missing or malformed X-Hub-Signature-256 header")
    provided_hex = signature_header[len("sha256=") :].strip().lower()
    if len(provided_hex) != 64:
        raise WebhookSignatureError("Invalid SHA-256 digest length in signature header")
    expected_hex = hmac.new(
        app_secret.strip().encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(provided_hex, expected_hex):
        raise WebhookSignatureError("Webhook HMAC-SHA256 signature mismatch")


def _decode_base64url(segment: str) -> bytes:
    """Decode an unpadded base64url segment cleanly."""
    padded = segment + "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise WebhookSignatureError("Malformed base64url encoding in signed_request") from exc


def verify_and_parse_meta_signed_request(
    signed_request: str | None,
    app_secret: str,
) -> MetaSignedRequestPayload:
    """Verify and decode Meta's HMAC-SHA256 ``signed_request`` payload.

    Used by the Meta Data Deletion Request Callback endpoint
    (``POST /webhooks/meta/data-deletion``).

    Args:
        signed_request: Raw ``"<encoded_sig>.<encoded_payload>"`` string sent by Meta.
        app_secret: Meta application secret (``META_APP_SECRET``).

    Returns:
        Validated :class:`MetaSignedRequestPayload`.

    Raises:
        WebhookSignatureError: When secret, signature, algorithm, JSON payload,
            or ``user_id`` is missing or invalid.
    """
    if not app_secret or not app_secret.strip():
        raise WebhookSignatureError("META_APP_SECRET is not configured on the server")
    if not signed_request or "." not in signed_request:
        raise WebhookSignatureError("Missing or malformed Meta signed_request")

    encoded_sig, encoded_payload = signed_request.split(".", 1)
    if not encoded_sig or not encoded_payload:
        raise WebhookSignatureError("Malformed Meta signed_request segments")

    decoded_sig = _decode_base64url(encoded_sig)
    raw_json_bytes = _decode_base64url(encoded_payload)

    expected_sig = hmac.new(
        app_secret.strip().encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(decoded_sig, expected_sig):
        raise WebhookSignatureError("Meta signed_request HMAC-SHA256 signature mismatch")

    try:
        data = json.loads(raw_json_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WebhookSignatureError("Meta signed_request payload is not valid JSON") from exc

    if not isinstance(data, dict):
        raise WebhookSignatureError("Meta signed_request payload must be a JSON object")

    algorithm = str(data.get("algorithm") or "").strip()
    if algorithm.upper() != "HMAC-SHA256":
        raise WebhookSignatureError(
            f"Unsupported Meta signed_request algorithm: {algorithm!r}"
        )

    user_id = str(data.get("user_id") or "").strip()
    if not user_id:
        raise WebhookSignatureError("Meta signed_request payload missing user_id")

    raw_issued_at = data.get("issued_at")
    issued_at = int(raw_issued_at) if isinstance(raw_issued_at, (int, float)) else None
    return MetaSignedRequestPayload(
        algorithm=algorithm,
        user_id=user_id,
        issued_at=issued_at,
        raw_payload=data,
    )


def build_meta_data_deletion_response(
    user_id: str,
    status_url_base: str,
    confirmation_code: str | None = None,
) -> MetaDataDeletionResponse:
    """Build Meta's required JSON payload for Data Deletion Request Callbacks."""
    cleaned_user = user_id.strip()
    if not cleaned_user:
        raise ValueError("user_id must not be empty")
    cleaned_base = status_url_base.strip()
    if not cleaned_base:
        raise ValueError("status_url_base must not be empty")
    code = confirmation_code or f"kifi_del_{secrets.token_hex(6)}"
    separator = "&" if "?" in cleaned_base else "?"
    return MetaDataDeletionResponse(
        url=f"{cleaned_base}{separator}code={code}",
        confirmation_code=code,
    )


def _extract_attachments(raw_attachments: Any) -> list[dict[str, Any]]:
    """Normalize Meta attachment descriptors safely (including modern ``ig_post``)."""
    if not isinstance(raw_attachments, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw_attachments:
        if not isinstance(item, dict):
            continue
        att_type = str(item.get("type") or "unknown")
        payload = item.get("payload")
        payload_dict = payload if isinstance(payload, dict) else {}
        url = payload_dict.get("url")
        if att_type == "ig_post":
            # Modern IG payloads may omit legacy "share" keys.
            normalized.append(
                {
                    "type": "ig_post",
                    "url": url,
                    "title": payload_dict.get("title"),
                }
            )
        else:
            normalized.append({"type": att_type, "url": url})
    return normalized


def _timestamp_from_ms(raw_ts: Any) -> datetime:
    """Convert Meta millisecond epoch timestamp into a UTC-aware datetime."""
    if isinstance(raw_ts, (int, float)) and raw_ts > 0:
        return datetime.fromtimestamp(float(raw_ts) / 1000.0, tz=UTC)
    return datetime.now(UTC)


async def _parse_page_or_ig_payload(
    payload: dict[str, Any],
    account_resolver: AccountResolver,
    *,
    expected_object: str,
    platform: Literal["messenger", "instagram"],
    include_empty_text: bool = False,
) -> list[IncomingMessageEvent]:
    """Parse a Messenger (``page``) or Instagram (``instagram``) webhook body."""
    if not isinstance(payload, dict):
        logger.warning("Ignoring non-dict Meta %s webhook payload", platform)
        return []

    obj = str(payload.get("object") or "").strip().lower()
    if obj != expected_object:
        logger.debug(
            "Ignoring Meta %s webhook with mismatched object=%r (expected %r)",
            platform,
            obj,
            expected_object,
        )
        return []

    entries = payload.get("entry")
    if not isinstance(entries, list):
        return []

    events: list[IncomingMessageEvent] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        messaging_list = entry.get("messaging")
        if not isinstance(messaging_list, list):
            continue

        for item in messaging_list:
            if not isinstance(item, dict):
                continue

            # Drop delivery, read, reaction, and handover control events.
            if any(k in item for k in ("delivery", "read", "reaction")):
                continue
            if "messaging_handovers" in item:
                handover = item.get("messaging_handovers")
                reason = (
                    handover.get("handoff_reason")
                    if isinstance(handover, dict)
                    else None
                )
                logger.info(
                    "Ignoring Meta messaging_handovers event on %s (reason=%r)",
                    platform,
                    reason,
                )
                continue

            message = item.get("message")
            if not isinstance(message, dict):
                continue

            # Strictly ignore self-echoes to prevent infinite reply loops.
            if message.get("is_echo") is True:
                continue

            sender = item.get("sender")
            recipient = item.get("recipient")
            if not isinstance(sender, dict) or not isinstance(recipient, dict):
                continue

            contact_id = str(sender.get("id") or "").strip()
            account_id = str(recipient.get("id") or "").strip()
            message_id = str(message.get("mid") or "").strip()
            if not contact_id or not account_id or not message_id:
                continue

            resolved = await account_resolver.resolve_account(platform, account_id)
            if resolved is None:
                logger.warning(
                    "Unmapped Meta %s account_id=%s; skipping message_id=%s",
                    platform,
                    account_id,
                    message_id,
                )
                continue
            workspace_id, _persona_id = resolved

            raw_text = message.get("text")
            text = raw_text if isinstance(raw_text, str) else ""
            attachments = _extract_attachments(message.get("attachments"))

            reply_to = message.get("reply_to")
            reply_to_id: str | None = None
            raw_metadata: dict[str, Any] = {}
            if isinstance(reply_to, dict):
                if reply_to.get("mid"):
                    reply_to_id = str(reply_to["mid"])
                story = reply_to.get("story")
                if isinstance(story, dict):
                    if story.get("id") and reply_to_id is None:
                        reply_to_id = str(story["id"])
                    raw_metadata["story_reply"] = {
                        "id": story.get("id"),
                        "url": story.get("url"),
                    }

            if not text.strip() and not include_empty_text:
                logger.info(
                    "Skipping non-text Meta %s message_id=%s (attachments=%d)",
                    platform,
                    message_id,
                    len(attachments),
                )
                continue

            contact_name = str(
                sender.get("username") or sender.get("name") or contact_id
            )
            events.append(
                IncomingMessageEvent(
                    workspace_id=workspace_id,
                    platform=platform,
                    account_id=account_id,
                    contact_id=contact_id,
                    contact_name=contact_name,
                    message_id=message_id,
                    text=text,
                    timestamp=_timestamp_from_ms(item.get("timestamp")),
                    reply_to_id=reply_to_id,
                    attachments=attachments,
                    raw_metadata=raw_metadata,
                )
            )
    return events


async def parse_messenger_webhook_payload(
    payload: dict[str, Any],
    account_resolver: AccountResolver,
    *,
    include_empty_text: bool = False,
) -> list[IncomingMessageEvent]:
    """Parse a Facebook Page / Messenger webhook payload (``object == "page"``)."""
    return await _parse_page_or_ig_payload(
        payload,
        account_resolver,
        expected_object="page",
        platform="messenger",
        include_empty_text=include_empty_text,
    )


async def parse_instagram_webhook_payload(
    payload: dict[str, Any],
    account_resolver: AccountResolver,
    *,
    include_empty_text: bool = False,
) -> list[IncomingMessageEvent]:
    """Parse an Instagram webhook payload (``object == "instagram"``)."""
    return await _parse_page_or_ig_payload(
        payload,
        account_resolver,
        expected_object="instagram",
        platform="instagram",
        include_empty_text=include_empty_text,
    )


async def parse_meta_webhook_payload(
    payload: dict[str, Any],
    account_resolver: AccountResolver,
    *,
    include_empty_text: bool = False,
) -> list[IncomingMessageEvent]:
    """Dispatch a verified Meta webhook payload strictly by its ``object`` field.

    Routes ``"page"`` -> Messenger, ``"instagram"`` -> Instagram, and
    ``"whatsapp_business_account"`` -> WhatsApp Cloud API.
    """
    if not isinstance(payload, dict):
        logger.warning("Ignoring non-dict Meta webhook payload")
        return []

    obj = str(payload.get("object") or "").strip().lower()
    if obj == "page":
        return await parse_messenger_webhook_payload(
            payload, account_resolver, include_empty_text=include_empty_text
        )
    if obj == "instagram":
        return await parse_instagram_webhook_payload(
            payload, account_resolver, include_empty_text=include_empty_text
        )
    if obj == "whatsapp_business_account":
        return await parse_whatsapp_webhook_payload(
            payload, account_resolver, include_empty_text=include_empty_text
        )
    logger.debug("Ignoring unsupported Meta webhook object=%r", obj)
    return []


def _is_window_expired_error(response_json: dict[str, Any]) -> bool:
    """Detect Meta 24-hour messaging window or policy restriction errors."""
    err = response_json.get("error")
    if not isinstance(err, dict):
        return False
    code = err.get("code")
    subcode = err.get("error_subcode")
    message = str(err.get("message") or "").lower()
    if code == 100 and subcode == _BUSINESS_AGENT_OWNERSHIP_SUBCODE:
        return False
    if subcode in _WINDOW_EXPIRED_SUBCODES:
        return True
    if code in _WINDOW_EXPIRED_CODES and (
        any(phrase in message for phrase in _WINDOW_EXPIRED_PHRASES) or code == 2018278
    ):
        return True
    return any(phrase in message for phrase in _WINDOW_EXPIRED_PHRASES)


def _is_business_agent_ownership_error(response_json: dict[str, Any]) -> bool:
    """Detect Meta Business Agent thread-ownership error (code=100, subcode=2534037)."""
    err = response_json.get("error")
    if not isinstance(err, dict):
        return False
    return (
        err.get("code") == 100
        and err.get("error_subcode") == _BUSINESS_AGENT_OWNERSHIP_SUBCODE
    )


class MetaGraphSender:
    """Outbound sender for Messenger and Instagram via the Meta Graph API.

    Args:
        platform: ``"messenger"`` or ``"instagram"``.
        account_resolver: Resolver supplying outbound Page/IG access tokens.
        graph_api_version: Graph API version prefix (defaults to
            ``META_GRAPH_API_VERSION``).
        typing_delay_min_s: Minimum inter-bubble pacing delay in seconds.
        typing_delay_max_s: Maximum inter-bubble pacing delay in seconds.
        max_retries: Bounded retry attempts for HTTP ``429`` / transient ``5xx``.
        client: Optional injected ``httpx.AsyncClient`` (useful for tests).
    """

    def __init__(
        self,
        *,
        platform: Literal["messenger", "instagram"],
        account_resolver: AccountResolver,
        graph_api_version: str | None = None,
        ig_graph_base_url: str | None = None,
        fb_graph_base_url: str | None = None,
        typing_delay_min_s: float | None = None,
        typing_delay_max_s: float | None = None,
        max_retries: int = 2,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize Meta Graph API sender settings and optional HTTP client."""
        self.platform = platform
        self._account_resolver = account_resolver
        self.graph_api_version = (
            graph_api_version or settings.meta_graph_api_version
        ).strip()
        self.ig_graph_base_url = (
            (ig_graph_base_url or settings.meta_ig_graph_base_url).strip().rstrip("/")
        )
        self.fb_graph_base_url = (
            (fb_graph_base_url or settings.meta_fb_graph_base_url).strip().rstrip("/")
        )
        self.typing_delay_min_s = (
            typing_delay_min_s
            if typing_delay_min_s is not None
            else settings.live_typing_delay_min_s
        )
        self.typing_delay_max_s = (
            typing_delay_max_s
            if typing_delay_max_s is not None
            else settings.live_typing_delay_max_s
        )
        self.max_retries = max(0, max_retries)
        self._client = client

    async def _messages_url(self, workspace_id: str, account_id: str) -> str:
        """Select ``graph.instagram.com`` or ``graph.facebook.com`` via auth mode.

        Standalone ``instagram_login`` routes to ``META_IG_GRAPH_BASE_URL``
        (``graph.instagram.com``), whereas both ``facebook_page`` and
        ``unified_login`` route to ``META_FB_GRAPH_BASE_URL``
        (``graph.facebook.com``).
        """
        mode = "instagram_login" if self.platform == "instagram" else "facebook_page"
        resolver_fn = getattr(self._account_resolver, "get_meta_auth_mode", None)
        if resolver_fn is not None:
            mode = await resolver_fn(workspace_id, self.platform, account_id)
        base = (
            self.ig_graph_base_url
            if mode == "instagram_login"
            else self.fb_graph_base_url
        )
        return f"{base}/{self.graph_api_version}/{account_id}/messages"

    async def _post_with_retry(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        token: str,
        json_body: dict[str, Any],
    ) -> httpx.Response:
        """POST to Meta Graph API with bounded backoff for 429 and transient 5xx."""
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        attempt = 0
        while True:
            try:
                response = await client.post(url, headers=headers, json=json_body)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise PlatformDeliveryError(
                        f"Meta {self.platform} network error: {exc}"
                    ) from exc
                await asyncio.sleep(0.25 * (2**attempt))
                attempt += 1
                continue

            if response.status_code < 400:
                return response

            try:
                payload = response.json()
            except ValueError:
                payload = {}

            # Never blindly retry 24-hour window or Business Agent ownership errors.
            if isinstance(payload, dict) and _is_business_agent_ownership_error(
                payload
            ):
                err_msg = str(
                    (payload.get("error") or {}).get("message")
                    or "thread owned by Meta Business Agent"
                )
                raise PlatformDeliveryError(
                    f"Meta {self.platform} Business Agent ownership conflict (subcode=2534037): {err_msg}"
                )
            if isinstance(payload, dict) and _is_window_expired_error(payload):
                err_msg = str(
                    (payload.get("error") or {}).get("message") or "window closed"
                )
                raise MessagingWindowExpiredError(
                    f"Meta {self.platform} 24-hour messaging window expired: {err_msg}"
                )

            if response.status_code == 429 or 500 <= response.status_code < 600:
                if attempt >= self.max_retries:
                    if response.status_code == 429:
                        retry_hdr = response.headers.get("Retry-After")
                        retry_after = (
                            int(retry_hdr)
                            if retry_hdr and retry_hdr.isdigit()
                            else None
                        )
                        raise RateLimitedError(
                            f"Meta {self.platform} rate limited (HTTP 429)",
                            retry_after=retry_after,
                        )
                    raise PlatformDeliveryError(
                        f"Meta {self.platform} transient failure: HTTP {response.status_code}"
                    )
                await asyncio.sleep(0.25 * (2**attempt))
                attempt += 1
                continue

            raise PlatformDeliveryError(
                f"Meta {self.platform} delivery rejected: HTTP {response.status_code}"
            )

    async def _send_typing_best_effort(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        token: str,
        contact_id: str,
    ) -> None:
        """Send best-effort ``typing_on`` indicator without failing reply delivery."""
        try:
            await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "recipient": {"id": contact_id},
                    "sender_action": "typing_on",
                },
            )
        except httpx.HTTPError as exc:
            logger.debug("Meta typing_on failed (ignored): %s", exc)

    async def send_reply_parts(
        self,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Send typing indicator + sequential text bubbles via Meta Graph API.

        Raises:
            MessagingWindowExpiredError: When Meta's 24-hour window is closed.
            RateLimitedError: When HTTP ``429`` persists after bounded retries.
            PlatformDeliveryError: When token is missing or Graph rejects delivery.
        """
        non_empty = [p.strip() for p in parts if p and p.strip()]
        if self.platform == "instagram":
            split_parts: list[str] = []
            for p in non_empty:
                split_parts.extend(split_utf8_bytes(p, _INSTAGRAM_MAX_UTF8_BYTES))
            non_empty = split_parts
        if not non_empty:
            return OutgoingReplyResult(
                platform=self.platform,
                account_id=account_id,
                contact_id=contact_id,
                status="sent",
                parts_sent=0,
            )

        token = await self._account_resolver.get_outbound_token(
            workspace_id, self.platform, account_id
        )
        if not token:
            raise PlatformDeliveryError(
                f"Missing outbound access token for ({workspace_id}, {self.platform}, {account_id})"
            )

        url = await self._messages_url(workspace_id, account_id)
        owns_client = self._client is None
        client = (
            self._client
            if self._client is not None
            else httpx.AsyncClient(timeout=15.0)
        )
        sent_ids: list[str] = []
        try:
            await self._send_typing_best_effort(
                client, url, token=token, contact_id=contact_id
            )
            for idx, part in enumerate(non_empty):
                if idx > 0 and self.typing_delay_max_s > 0:
                    delay = random.uniform(
                        self.typing_delay_min_s, self.typing_delay_max_s
                    )
                    await asyncio.sleep(delay)
                resp = await self._post_with_retry(
                    client,
                    url,
                    token=token,
                    json_body={
                        "recipient": {"id": contact_id},
                        "messaging_type": "RESPONSE",
                        "message": {"text": part},
                    },
                )
                try:
                    data = resp.json()
                    msg_id = str(data.get("message_id") or "")
                except ValueError:
                    msg_id = ""
                if msg_id:
                    sent_ids.append(msg_id)
        finally:
            if owns_client:
                await client.aclose()

        return OutgoingReplyResult(
            platform=self.platform,
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=sent_ids,
            parts_sent=len(non_empty),
            status="sent",
        )
