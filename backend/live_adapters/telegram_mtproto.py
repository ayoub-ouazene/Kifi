"""Live Telegram MTProto listener and outbound sender reusing TelegramBridge."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError

from integrations.telegram import TelegramBridge, _resolve_credentials

from .config import settings
from .exceptions import PlatformDeliveryError, RateLimitedError
from .schemas import IncomingMessageEvent, OutgoingReplyResult

logger = logging.getLogger(__name__)

IncomingEventCallback = Callable[[IncomingMessageEvent], Awaitable[Any]]


def _build_contact_name(sender: Any, fallback_id: str) -> str:
    """Build a readable sender label from a Telethon user entity."""
    if sender is None:
        return fallback_id
    first = getattr(sender, "first_name", None) or ""
    last = getattr(sender, "last_name", None) or ""
    full = f"{first} {last}".strip()
    if full:
        return full
    username = getattr(sender, "username", None)
    if username:
        return f"@{username}"
    return fallback_id


def _build_bridge() -> TelegramBridge:
    """Construct a :class:`TelegramBridge` using existing integration credentials."""
    api_id, api_hash = _resolve_credentials()
    return TelegramBridge(api_id=api_id, api_hash=api_hash)


class TelegramLiveListener:
    """Manages live ``events.NewMessage`` MTProto listeners for active user sessions.

    Reuses :class:`integrations.telegram.TelegramBridge` so all sessions remain
    strictly in-memory ``StringSession`` instances with consistent device metadata.
    """

    def __init__(
        self,
        *,
        on_incoming: IncomingEventCallback,
        bridge: TelegramBridge | None = None,
    ) -> None:
        """Initialize the listener manager with an incoming-event callback."""
        self._on_incoming = on_incoming
        self._bridge = bridge
        self._clients: dict[str, TelegramClient] = {}

    def _get_bridge(self) -> TelegramBridge:
        if self._bridge is None:
            self._bridge = _build_bridge()
        return self._bridge

    def get_client(self, account_id: str) -> TelegramClient | None:
        """Return the active ``TelegramClient`` registered for *account_id*."""
        return self._clients.get(account_id)

    async def handle_new_message(
        self,
        event: Any,
        *,
        workspace_id: str,
        account_id: str,
    ) -> IncomingMessageEvent | None:
        """Apply strict DM guards and emit a normalized :class:`IncomingMessageEvent`.

        Ignores self-sent messages, groups/channels, bots, service actions, and
        media-only messages with no text.
        """
        if getattr(event, "out", False):
            return None
        if not getattr(event, "is_private", False):
            return None

        message = getattr(event, "message", event)
        if getattr(message, "action", None) is not None:
            return None

        sender = None
        if hasattr(event, "get_sender"):
            try:
                sender = await event.get_sender()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Could not fetch Telegram sender: %s", exc)
        if sender is not None and getattr(sender, "bot", False):
            return None

        raw_text = (
            getattr(message, "raw_text", None) or getattr(message, "text", None) or ""
        )
        text = str(raw_text).strip()
        if not text:
            logger.info(
                "Skipping media-only/empty Telegram message on account_id=%s",
                account_id,
            )
            return None

        sender_id = getattr(event, "sender_id", None) or getattr(sender, "id", None)
        chat_id = getattr(event, "chat_id", None) or sender_id
        if chat_id is None:
            return None
        contact_id = str(chat_id)
        contact_name = _build_contact_name(sender, contact_id)
        msg_id = str(getattr(message, "id", ""))
        if not msg_id:
            return None

        msg_date = getattr(message, "date", None)
        if isinstance(msg_date, datetime):
            ts = (
                msg_date
                if msg_date.tzinfo is not None
                else msg_date.replace(tzinfo=UTC)
            )
        else:
            ts = datetime.now(UTC)

        reply_to_raw = getattr(message, "reply_to_msg_id", None)
        reply_to_id = str(reply_to_raw) if reply_to_raw is not None else None
        username = getattr(sender, "username", None)

        normalized = IncomingMessageEvent(
            workspace_id=workspace_id,
            platform="telegram",
            account_id=account_id,
            contact_id=contact_id,
            contact_name=contact_name,
            message_id=msg_id,
            text=text,
            timestamp=ts,
            reply_to_id=reply_to_id,
            raw_metadata={"username": username} if username else {},
        )
        await self._on_incoming(normalized)
        return normalized

    async def start_for_account(
        self,
        *,
        workspace_id: str,
        account_id: str,
        session_string: str,
        client: TelegramClient | None = None,
    ) -> TelegramClient:
        """Connect a ``StringSession`` client and register its NewMessage handler."""
        await self.stop_for_account(account_id)
        tg_client = (
            client
            if client is not None
            else self._get_bridge()._create_client(session_string)
        )

        @tg_client.on(events.NewMessage(incoming=True))
        async def _on_event(event: Any) -> None:
            await self.handle_new_message(
                event,
                workspace_id=workspace_id,
                account_id=account_id,
            )

        await tg_client.connect()
        self._clients[account_id] = tg_client
        logger.info("Started Telegram live listener for account_id=%s", account_id)
        return tg_client

    async def stop_for_account(self, account_id: str) -> None:
        """Disconnect and remove the listener client for *account_id*, if active."""
        tg_client = self._clients.pop(account_id, None)
        if tg_client is not None:
            await tg_client.disconnect()
            logger.info("Stopped Telegram live listener for account_id=%s", account_id)

    async def stop_all(self) -> None:
        """Disconnect every active Telegram listener client cleanly."""
        for account_id in list(self._clients.keys()):
            await self.stop_for_account(account_id)


class TelegramLiveSender:
    """Outbound Telegram MTProto sender with typing indicator and FloodWait safety."""

    def __init__(
        self,
        *,
        client_provider: Callable[[str, str], TelegramClient | None],
        typing_delay_min_s: float | None = None,
        typing_delay_max_s: float | None = None,
    ) -> None:
        """Initialize the sender with a callable returning the active Telethon client."""
        self._client_provider = client_provider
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

    async def send_reply_parts(
        self,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Send typing action + sequential reply messages over MTProto.

        Raises:
            PlatformDeliveryError: If no active client exists for *account_id*.
            RateLimitedError: If Telegram raises ``FloodWaitError``.
        """
        non_empty = [p.strip() for p in parts if p and p.strip()]
        if not non_empty:
            return OutgoingReplyResult(
                platform="telegram",
                account_id=account_id,
                contact_id=contact_id,
                status="sent",
                parts_sent=0,
            )

        client = self._client_provider(workspace_id, account_id)
        if client is None:
            raise PlatformDeliveryError(
                f"No active Telegram client for ({workspace_id}, {account_id})"
            )

        entity: int | str = (
            int(contact_id) if contact_id.lstrip("-").isdigit() else contact_id
        )
        sent_ids: list[str] = []
        try:
            async with client.action(entity, "typing"):
                for idx, part in enumerate(non_empty):
                    if idx > 0 and self.typing_delay_max_s > 0:
                        delay = random.uniform(
                            self.typing_delay_min_s, self.typing_delay_max_s
                        )
                        await asyncio.sleep(delay)
                    sent = await client.send_message(entity, part)
                    msg_id = getattr(sent, "id", None)
                    if msg_id is not None:
                        sent_ids.append(str(msg_id))
        except FloodWaitError as exc:
            wait_s = int(getattr(exc, "seconds", 0) or 0)
            logger.warning(
                "Telegram FloodWaitError (%ss) sending to contact_id=%s",
                wait_s,
                contact_id,
            )
            raise RateLimitedError(
                f"Telegram FloodWait: retry after {wait_s}s",
                retry_after=wait_s,
            ) from exc

        return OutgoingReplyResult(
            platform="telegram",
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=sent_ids,
            parts_sent=len(non_empty),
            status="sent",
        )
