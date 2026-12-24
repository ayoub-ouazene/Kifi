"""WhatsApp Business Cloud API webhook parser and outbound sender.

Supports both standard E.164/``wa_id`` phone recipients and WhatsApp's 2026
Business-Scoped User IDs (``BSUID``, e.g., ``US.13491208655302741918``) for
username-adopted users whose phone numbers are omitted from webhooks.
"""

import asyncio
import logging
import random
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from .config import settings
from .exceptions import (
    MessagingWindowExpiredError,
    PlatformDeliveryError,
    RateLimitedError,
)
from .interfaces import AccountResolver
from .schemas import IncomingMessageEvent, OutgoingReplyResult

logger = logging.getLogger(__name__)

WHATSAPP_MAX_MESSAGE_LENGTH = 4096

_WINDOW_EXPIRED_CODES: set[int] = {131047}
_BILLING_ERROR_CODES: set[int] = {131042}
_WINDOW_EXPIRED_PHRASES: tuple[str, ...] = (
    "re-engagement message",
    "24-hour",
    "24 hours",
    "customer service window",
    "outside the allowed window",
)
_BILLING_ERROR_PHRASES: tuple[str, ...] = (
    "payment",
    "billing",
    "eligibility payment issue",
)
_BSUID_PATTERN = re.compile(r"^[A-Za-z]{2}\.[A-Za-z0-9._-]+$")
_IGNORED_MESSAGE_TYPES: set[str] = {"reaction", "system", "unsupported"}


def is_bsuid(identifier: str) -> bool:
    """Return ``True`` if *identifier* matches a WhatsApp Business-Scoped User ID."""
    cleaned = identifier.strip()
    if _BSUID_PATTERN.match(cleaned):
        return True
    return any(ch.isalpha() or ch == "." for ch in cleaned)


def split_whatsapp_text(
    text: str, max_chars: int = WHATSAPP_MAX_MESSAGE_LENGTH
) -> list[str]:
    """Split text cleanly into chunks strictly ``<= max_chars`` characters."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if max_chars < 2:
        raise ValueError("max_chars must be >= 2")
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while remaining:
        if len(remaining) <= max_chars:
            chunks.append(remaining)
            break
        prefix = remaining[:max_chars]
        split_at = -1
        for sep in ("\n\n", "\n", " "):
            idx = prefix.rfind(sep)
            if idx > 0:
                split_at = idx
                break
        if split_at > 0:
            part = remaining[:split_at].rstrip()
            remaining = remaining[split_at:].lstrip()
        else:
            part = prefix
            remaining = remaining[max_chars:].lstrip()
        if part:
            chunks.append(part)
    return chunks


def _timestamp_from_unix(raw_ts: Any) -> datetime:
    """Convert WhatsApp Unix epoch seconds (str or number) into UTC datetime."""
    try:
        seconds = float(raw_ts)
        if seconds > 0:
            return datetime.fromtimestamp(seconds, tz=UTC)
    except (TypeError, ValueError):
        pass
    return datetime.now(UTC)


def _index_contacts(raw_contacts: Any) -> dict[str, dict[str, Any]]:
    """Index ``value.contacts[]`` entries by both ``user_id`` (BSUID) and ``wa_id``."""
    indexed: dict[str, dict[str, Any]] = {}
    if not isinstance(raw_contacts, list):
        return indexed
    for entry in raw_contacts:
        if not isinstance(entry, dict):
            continue
        user_id = str(entry.get("user_id") or "").strip()
        wa_id = str(entry.get("wa_id") or "").strip()
        if user_id:
            indexed[user_id] = entry
        if wa_id:
            indexed[wa_id] = entry
    return indexed


def _extract_whatsapp_text_and_attachments(
    message: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    """Extract text body and attachment descriptor from a WhatsApp message dict."""
    msg_type = str(message.get("type") or "unknown").strip().lower()
    if msg_type == "text":
        text_obj = message.get("text")
        body = text_obj.get("body") if isinstance(text_obj, dict) else ""
        return (body if isinstance(body, str) else ""), []

    media_obj = message.get(msg_type)
    attachments: list[dict[str, Any]] = []
    if isinstance(media_obj, dict):
        attachments.append(
            {
                "type": msg_type,
                "id": media_obj.get("id"),
                "mime_type": media_obj.get("mime_type"),
                "caption": media_obj.get("caption"),
            }
        )
        caption = media_obj.get("caption")
        if isinstance(caption, str) and caption.strip():
            return caption, attachments
    else:
        attachments.append({"type": msg_type})
    return "", attachments


async def parse_whatsapp_webhook_payload(
    payload: dict[str, Any],
    account_resolver: AccountResolver,
    *,
    include_empty_text: bool = False,
) -> list[IncomingMessageEvent]:
    """Parse a verified WhatsApp Business Cloud API webhook payload.

    Handles ``object == "whatsapp_business_account"``, processes
    ``field == "messages"``, logs/skips ``field == "smb_message_echoes"``
    (preventing Coexistence phone-app self-reply loops), ignores
    ``value.statuses[]``, and preserves **BSUID** (``from_user_id`` /
    ``user_id``) when ``wa_id`` or ``from`` is omitted.

    Args:
        payload: Parsed JSON webhook body from Meta.
        account_resolver: Resolver mapping ``("whatsapp", phone_number_id)``
            to ``(workspace_id, persona_id)``.
        include_empty_text: When ``False`` (default), skips media-only events
            without text/caption so empty strings never enter RAG inference.

    Returns:
        List of normalized :class:`IncomingMessageEvent` objects.
    """
    if not isinstance(payload, dict):
        logger.warning("Ignoring non-dict WhatsApp webhook payload")
        return []

    obj = str(payload.get("object") or "").strip().lower()
    if obj != "whatsapp_business_account":
        logger.debug("Ignoring non-WhatsApp webhook object=%r", obj)
        return []

    entries = payload.get("entry")
    if not isinstance(entries, list):
        return []

    events: list[IncomingMessageEvent] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes")
        if not isinstance(changes, list):
            continue

        for change in changes:
            if not isinstance(change, dict):
                continue
            field = str(change.get("field") or "").strip().lower()
            value = change.get("value")
            if not isinstance(value, dict):
                continue

            if field == "smb_message_echoes":
                logger.info(
                    "Ignoring WhatsApp smb_message_echoes (Coexistence phone-app reply)"
                )
                continue
            if field != "messages":
                logger.debug("Ignoring WhatsApp webhook field=%r", field)
                continue

            metadata = value.get("metadata")
            account_id = (
                str(metadata.get("phone_number_id") or "").strip()
                if isinstance(metadata, dict)
                else ""
            )

            statuses = value.get("statuses")
            if isinstance(statuses, list) and statuses:
                for st in statuses:
                    if isinstance(st, dict):
                        logger.info(
                            "Ignoring WhatsApp status update id=%s status=%r phone_number_id=%s",
                            st.get("id"),
                            st.get("status"),
                            account_id,
                        )

            messages = value.get("messages")
            if not isinstance(messages, list) or not messages:
                continue

            if not account_id:
                logger.warning(
                    "WhatsApp webhook messages missing metadata.phone_number_id; skipping"
                )
                continue

            resolved = await account_resolver.resolve_account("whatsapp", account_id)
            if resolved is None:
                logger.warning(
                    "Unmapped WhatsApp phone_number_id=%s; skipping %d message(s)",
                    account_id,
                    len(messages),
                )
                continue
            workspace_id, _persona_id = resolved

            contacts_idx = _index_contacts(value.get("contacts"))

            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                msg_type = str(msg.get("type") or "").strip().lower()
                if msg_type in _IGNORED_MESSAGE_TYPES:
                    continue

                message_id = str(msg.get("id") or "").strip()
                if not message_id:
                    continue

                # BSUID compatibility (2026): do NOT require wa_id or msg["from"].
                raw_from = str(msg.get("from") or "").strip()
                raw_from_user_id = str(
                    msg.get("from_user_id") or msg.get("user_id") or ""
                ).strip()
                contact_entry = (
                    contacts_idx.get(raw_from_user_id)
                    or contacts_idx.get(raw_from)
                    or {}
                )
                bsuid = (
                    raw_from_user_id or str(contact_entry.get("user_id") or "").strip()
                )
                wa_id = raw_from or str(contact_entry.get("wa_id") or "").strip()

                contact_id = bsuid or wa_id
                if not contact_id:
                    logger.warning(
                        "Skipping WhatsApp message_id=%s with neither BSUID nor wa_id",
                        message_id,
                    )
                    continue

                text, attachments = _extract_whatsapp_text_and_attachments(msg)
                if not text.strip() and not include_empty_text:
                    logger.info(
                        "Skipping non-text WhatsApp message_id=%s (type=%s attachments=%d)",
                        message_id,
                        msg_type,
                        len(attachments),
                    )
                    continue

                profile = contact_entry.get("profile")
                profile_name = (
                    str(profile.get("name") or "").strip()
                    if isinstance(profile, dict)
                    else ""
                )
                contact_name = profile_name or wa_id or contact_id

                context = msg.get("context")
                reply_to_id = (
                    str(context.get("id"))
                    if isinstance(context, dict) and context.get("id")
                    else None
                )

                raw_metadata: dict[str, Any] = {
                    "phone_number_id": account_id,
                    "has_bsuid": bool(bsuid),
                }
                if bsuid:
                    raw_metadata["bsuid"] = bsuid
                if wa_id:
                    raw_metadata["wa_id"] = wa_id
                if isinstance(metadata, dict) and metadata.get("display_phone_number"):
                    raw_metadata["display_phone_number"] = metadata[
                        "display_phone_number"
                    ]

                events.append(
                    IncomingMessageEvent(
                        workspace_id=workspace_id,
                        platform="whatsapp",
                        account_id=account_id,
                        contact_id=contact_id,
                        contact_name=contact_name,
                        message_id=message_id,
                        text=text,
                        timestamp=_timestamp_from_unix(msg.get("timestamp")),
                        reply_to_id=reply_to_id,
                        attachments=attachments,
                        raw_metadata=raw_metadata,
                    )
                )

    return events


def _is_window_expired_error(response_json: dict[str, Any]) -> bool:
    """Detect WhatsApp 24-hour customer service window errors."""
    err = response_json.get("error")
    if not isinstance(err, dict):
        return False
    code = err.get("code")
    message = str(err.get("message") or "").lower()
    if code in _WINDOW_EXPIRED_CODES:
        return True
    return any(phrase in message for phrase in _WINDOW_EXPIRED_PHRASES)


def _is_billing_error(response_json: dict[str, Any]) -> bool:
    """Detect WhatsApp Cloud API billing/payment eligibility failures."""
    err = response_json.get("error")
    if not isinstance(err, dict):
        return False
    code = err.get("code")
    message = str(err.get("message") or "").lower()
    if code in _BILLING_ERROR_CODES:
        return True
    return any(phrase in message for phrase in _BILLING_ERROR_PHRASES)


def build_whatsapp_recipient_field(
    contact_id: str, *, force_bsuid: bool | None = None
) -> dict[str, str]:
    """Build ``{"recipient": ...}`` for BSUID or ``{"to": ...}`` for phone ``wa_id``.

    Meta's 2026 Cloud API forbids sending a BSUID in ``to``; BSUIDs must use
    the ``recipient`` field.
    """
    cleaned = contact_id.strip()
    use_bsuid = is_bsuid(cleaned) if force_bsuid is None else force_bsuid
    if use_bsuid:
        return {"recipient": cleaned}
    return {"to": cleaned}


class WhatsAppCloudSender:
    """Outbound sender for WhatsApp Business Cloud API (``v27.0`` default)."""

    def __init__(
        self,
        *,
        account_resolver: AccountResolver,
        graph_api_version: str | None = None,
        cloud_api_base_url: str | None = None,
        typing_delay_min_s: float | None = None,
        typing_delay_max_s: float | None = None,
        max_retries: int = 2,
        enable_read_receipt: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize WhatsApp Cloud API sender settings and optional HTTP client."""
        self._account_resolver = account_resolver
        self.graph_api_version = (
            graph_api_version or settings.meta_graph_api_version
        ).strip()
        self.cloud_api_base_url = (
            (cloud_api_base_url or settings.whatsapp_cloud_api_base_url)
            .strip()
            .rstrip("/")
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
        self.enable_read_receipt = enable_read_receipt
        self._client = client

    def _messages_url(self, phone_number_id: str) -> str:
        """Return the Cloud API ``/{version}/{phone_number_id}/messages`` URL."""
        return (
            f"{self.cloud_api_base_url}/{self.graph_api_version}"
            f"/{phone_number_id}/messages"
        )

    async def _post_with_retry(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        token: str,
        json_body: dict[str, Any],
    ) -> httpx.Response:
        """POST to WhatsApp Cloud API with bounded retry only on 429/5xx."""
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
                        f"WhatsApp Cloud API network error: {exc}"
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

            if isinstance(payload, dict) and _is_window_expired_error(payload):
                err_msg = str(
                    (payload.get("error") or {}).get("message")
                    or "24-hour customer service window closed"
                )
                raise MessagingWindowExpiredError(
                    f"WhatsApp 24-hour customer service window expired: {err_msg}"
                )
            if isinstance(payload, dict) and _is_billing_error(payload):
                err_msg = str(
                    (payload.get("error") or {}).get("message")
                    or "billing/payment method required"
                )
                raise PlatformDeliveryError(
                    f"WhatsApp Cloud API billing error (check Meta Billing Hub): {err_msg}"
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
                            "WhatsApp Cloud API rate limited (HTTP 429)",
                            retry_after=retry_after,
                        )
                    raise PlatformDeliveryError(
                        f"WhatsApp Cloud API transient failure: HTTP {response.status_code}"
                    )
                await asyncio.sleep(0.25 * (2**attempt))
                attempt += 1
                continue

            raise PlatformDeliveryError(
                f"WhatsApp Cloud API delivery rejected: HTTP {response.status_code}"
            )

    async def _send_read_best_effort(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        token: str,
        reply_to_message_id: str,
    ) -> None:
        """Send best-effort read + typing indicator when enabled."""
        try:
            await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "messaging_product": "whatsapp",
                    "status": "read",
                    "message_id": reply_to_message_id,
                    "typing_indicator": {"type": "text"},
                },
            )
        except httpx.HTTPError as exc:
            logger.debug("WhatsApp read/typing indicator failed (ignored): %s", exc)

    async def send_reply_parts(
        self,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
        *,
        force_bsuid: bool | None = None,
        reply_to_message_id: str | None = None,
    ) -> OutgoingReplyResult:
        """Send text bubbles to a WhatsApp phone ``wa_id`` or **BSUID** recipient.

        Raises:
            MessagingWindowExpiredError: When the 24-hour customer service
                window is closed (``code=131047``).
            RateLimitedError: When HTTP ``429`` persists past bounded retries.
            PlatformDeliveryError: On missing token, billing failure
                (``code=131042``), or rejected API request.
        """
        chunks: list[str] = []
        for part in parts:
            if part and part.strip():
                chunks.extend(split_whatsapp_text(part, WHATSAPP_MAX_MESSAGE_LENGTH))

        if not chunks:
            return OutgoingReplyResult(
                platform="whatsapp",
                account_id=account_id,
                contact_id=contact_id,
                status="sent",
                parts_sent=0,
            )

        token = await self._account_resolver.get_outbound_token(
            workspace_id, "whatsapp", account_id
        )
        if not token:
            raise PlatformDeliveryError(
                f"Missing WhatsApp access token for ({workspace_id}, whatsapp, {account_id})"
            )

        url = self._messages_url(account_id)
        recipient_fields = build_whatsapp_recipient_field(
            contact_id, force_bsuid=force_bsuid
        )
        owns_client = self._client is None
        client = (
            self._client
            if self._client is not None
            else httpx.AsyncClient(timeout=15.0)
        )
        sent_ids: list[str] = []
        try:
            if self.enable_read_receipt and reply_to_message_id:
                await self._send_read_best_effort(
                    client,
                    url,
                    token=token,
                    reply_to_message_id=reply_to_message_id,
                )
            for idx, chunk in enumerate(chunks):
                if idx > 0 and self.typing_delay_max_s > 0:
                    delay = random.uniform(
                        self.typing_delay_min_s, self.typing_delay_max_s
                    )
                    await asyncio.sleep(delay)
                body: dict[str, Any] = {
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    **recipient_fields,
                    "type": "text",
                    "text": {"body": chunk},
                }
                resp = await self._post_with_retry(
                    client, url, token=token, json_body=body
                )
                try:
                    data = resp.json()
                    msgs = data.get("messages")
                    msg_id = (
                        str(msgs[0].get("id") or "")
                        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict)
                        else ""
                    )
                except ValueError:
                    msg_id = ""
                if msg_id:
                    sent_ids.append(msg_id)
        finally:
            if owns_client:
                await client.aclose()

        return OutgoingReplyResult(
            platform="whatsapp",
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=sent_ids,
            parts_sent=len(chunks),
            status="sent",
        )
