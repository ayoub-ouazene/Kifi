"""Primary Telegram live adapter via Official Telegram Business Bot (aiogram v3).

Separate from ``backend/telegram_bot/`` (the Escalation & Controls Bot) while
sharing ``OutboundSenderRegistry`` and ``LiveMessagePipeline``. Uses a single
central **Kifi Auto-Reply** bot with **Secretary Mode** (formerly Business Mode)
enabled in ``@BotFather``.
"""

import asyncio
import html
import logging
import os
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher, Router
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BotCommand, BusinessConnection, Message

from telegram_bot.schemas import AccountLinkRequest
from telegram_bot.webhook import (
    TelegramUpdateDedupStore,
    TelegramWebhookHandler,
    register_webhook,
    remove_webhook,
)

from .config import settings
from .exceptions import (
    MessagingWindowExpiredError,
    PlatformDeliveryError,
)
from .interfaces import BusinessConnectionStore, InMemoryBusinessConnectionStore
from .schemas import BusinessConnectionRecord, IncomingMessageEvent, OutgoingReplyResult

logger = logging.getLogger(__name__)

BUSINESS_ALLOWED_UPDATES: list[str] = [
    "message",
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
]

BUSINESS_BOT_COMMANDS: tuple[BotCommand, ...] = (
    BotCommand(command="start", description="Link your Telegram account to Kifi"),
    BotCommand(
        command="status",
        description="Check your Chat Automation connection status",
    ),
    BotCommand(
        command="help",
        description="How to connect, limit chats, and disconnect",
    ),
)

MAX_TELEGRAM_MESSAGE_LENGTH = 4096

_SENSITIVE_RIGHTS_FIELDS: tuple[str, ...] = (
    "can_delete_sent_messages",
    "can_delete_outgoing_messages",
    "can_delete_all_messages",
    "can_edit_name",
    "can_edit_bio",
    "can_edit_profile_photo",
    "can_edit_username",
    "can_change_gift_settings",
    "can_view_gifts_and_stars",
    "can_convert_gifts_to_stars",
    "can_transfer_and_upgrade_gifts",
    "can_transfer_stars",
    "can_manage_stories",
)

IncomingEventCallback = Callable[[IncomingMessageEvent], Awaitable[Any]]
ResolveOwnerWorkspaceCallback = Callable[[int, int], Awaitable[str | None]]
OnLinkAccountCallback = Callable[[AccountLinkRequest], Awaitable[bool]]

_WINDOW_ERROR_PHRASES: tuple[str, ...] = (
    "24 hours",
    "reply window",
    "business_peer_invalid",
    "business_connection_invalid",
)


def _utf16_len(text: str) -> int:
    """Return length of *text* measured in UTF-16 code units (Telegram's metric)."""
    return len(text.encode("utf-16-le")) // 2


def split_telegram_text(
    text: str, max_utf16_units: int = MAX_TELEGRAM_MESSAGE_LENGTH
) -> list[str]:
    """Split text cleanly so every chunk fits Telegram's 4,096 UTF-16 unit limit."""
    stripped = text.strip()
    if not stripped:
        return []
    if max_utf16_units < 2:
        raise ValueError("max_utf16_units must be >= 2")
    if _utf16_len(stripped) <= max_utf16_units:
        return [stripped]

    chunks: list[str] = []
    remaining = stripped
    while remaining:
        if _utf16_len(remaining) <= max_utf16_units:
            chunks.append(remaining)
            break

        used = 0
        split_idx = 0
        last_break = -1
        for idx, ch in enumerate(remaining):
            ch_units = _utf16_len(ch)
            if used + ch_units > max_utf16_units:
                break
            used += ch_units
            split_idx = idx + 1
            if ch.isspace():
                last_break = idx

        if last_break > 0:
            head = remaining[:last_break].rstrip()
            tail = remaining[last_break:].lstrip()
        else:
            head = remaining[:split_idx]
            tail = remaining[split_idx:].lstrip()

        if head:
            chunks.append(head)
        remaining = tail
    return chunks


def _extract_can_reply(connection: BusinessConnection) -> bool:
    """Extract ``can_reply`` using Bot API 9.0+ ``rights.can_reply`` first.

    Only falls back to the deprecated top-level ``BusinessConnection.can_reply``
    field when ``rights`` is ``None``.
    """
    rights = getattr(connection, "rights", None)
    if rights is not None:
        return bool(getattr(rights, "can_reply", False))
    return bool(getattr(connection, "can_reply", False))


def _extract_rights_dict(connection: BusinessConnection) -> dict[str, Any]:
    """Serialize Telegram ``BusinessBotRights`` safely when present."""
    rights = getattr(connection, "rights", None)
    if rights is None:
        return {}
    if hasattr(rights, "model_dump"):
        return dict(rights.model_dump(exclude_none=True))
    return {
        field: getattr(rights, field)
        for field in ("can_reply", "can_read_messages", *_SENSITIVE_RIGHTS_FIELDS)
        if getattr(rights, field, None) is not None
    }


def _find_sensitive_rights(rights_dict: dict[str, Any]) -> list[str]:
    """Return sensitive permissions enabled beyond reply/read."""
    return [field for field in _SENSITIVE_RIGHTS_FIELDS if bool(rights_dict.get(field))]


def _warn_if_shared_bot_token(business_token: str) -> None:
    """Warn if the Business Bot accidentally reuses ``TELEGRAM_BOT_TOKEN``."""
    escalation_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if escalation_token and escalation_token == business_token.strip():
        logger.warning(
            "TELEGRAM_BUSINESS_BOT_TOKEN matches TELEGRAM_BOT_TOKEN; "
            "Kifi Auto-Reply and the Escalation Bot must use separate bot tokens."
        )


def _format_contact_name(message: Message) -> str:
    """Build a display name from a Telegram ``business_message`` sender/chat."""
    sender = message.from_user
    if sender is not None:
        full = f"{sender.first_name or ''} {sender.last_name or ''}".strip()
        if full:
            return full
        if sender.username:
            return f"@{sender.username}"
    chat = message.chat
    full_chat = f"{getattr(chat, 'first_name', None) or ''} {getattr(chat, 'last_name', None) or ''}".strip()
    if full_chat:
        return full_chat
    if getattr(chat, "username", None):
        return f"@{chat.username}"
    return str(chat.id)


async def _find_owner_connection(
    store: BusinessConnectionStore, user_chat_id: int
) -> BusinessConnectionRecord | None:
    """Look up an owner's latest connection via ``get_connection_by_user_chat_id``."""
    finder = getattr(store, "get_connection_by_user_chat_id", None)
    if finder is None:
        return None
    return await finder(user_chat_id)


class TelegramBusinessBotAdapter:
    """Handles ``Kifi Auto-Reply`` commands, ``business_connection``, and ``business_message``.

    Strictly isolates tenants by ``(business_connection_id, message.chat.id)`` so
    two different business owners chatting with the same Telegram ``chat_id``
    never collide.
    """

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        on_incoming: IncomingEventCallback | None = None,
        on_link_account: OnLinkAccountCallback | None = None,
        connection_store: BusinessConnectionStore | None = None,
        resolve_owner_workspace: ResolveOwnerWorkspaceCallback | None = None,
        escalation_bot_username: str | None = None,
        bot: Bot | None = None,
        dispatcher: Dispatcher | None = None,
    ) -> None:
        """Initialize the central Kifi Auto-Reply bot adapter."""
        self.bot_token = (
            bot_token if bot_token is not None else settings.telegram_business_bot_token
        )
        self._on_incoming = on_incoming
        self._on_link_account = on_link_account
        self._connection_store: BusinessConnectionStore = (
            connection_store
            if connection_store is not None
            else InMemoryBusinessConnectionStore()
        )
        self._resolve_owner_workspace = resolve_owner_workspace
        self._escalation_bot_username = (
            escalation_bot_username.strip().lstrip("@")
            if escalation_bot_username is not None and escalation_bot_username.strip()
            else settings.escalation_bot_username
        )
        self._bot = bot
        self._dispatcher = dispatcher or Dispatcher()
        self._router = Router(name="kifi_telegram_business_bot")
        self._router.message.register(self.handle_start, CommandStart())
        self._router.message.register(self.handle_status, Command("status"))
        self._router.message.register(self.handle_help, Command("help"))
        self._router.business_connection.register(self.handle_business_connection)
        self._router.business_message.register(self.handle_business_message)
        self._dispatcher.include_router(self._router)

    @property
    def connection_store(self) -> BusinessConnectionStore:
        """Return the configured :class:`BusinessConnectionStore`."""
        return self._connection_store

    @property
    def dispatcher(self) -> Dispatcher:
        """Return the underlying ``aiogram.Dispatcher`` instance."""
        return self._dispatcher

    def _get_or_create_bot(self) -> Bot:
        if self._bot is None:
            if not self.bot_token or not self.bot_token.strip():
                raise PlatformDeliveryError(
                    "TELEGRAM_BUSINESS_BOT_TOKEN must be configured"
                )
            _warn_if_shared_bot_token(self.bot_token)
            self._bot = Bot(token=self.bot_token.strip())
        return self._bot

    def _format_escalation_bot_ref(self) -> str:
        if self._escalation_bot_username:
            return f"@{html.escape(self._escalation_bot_username)}"
        return "the separate Kifi Escalation Bot"

    async def handle_start(
        self, message: Message, command: CommandObject | None = None
    ) -> None:
        """Handle ``/start`` (with optional deep-link token) in private chats only."""
        if getattr(message.chat, "type", None) != "private":
            return

        token = (command.args or "").strip() if command is not None else ""
        if token and self._on_link_account is not None:
            sender = message.from_user
            username = sender.username if sender is not None else None
            linked = await self._on_link_account(
                AccountLinkRequest(
                    token=token,
                    telegram_chat_id=message.chat.id,
                    telegram_username=username,
                )
            )
            if linked:
                await message.answer(
                    "<b>Kifi Auto-Reply linked.</b>\n\n"
                    "Next, enable Chat Automation:\n"
                    "1. Open <b>Telegram → Settings → Chat Automation</b>.\n"
                    "2. Select this bot and choose which private 1:1 chats Kifi handles.\n"
                    "3. Grant <b>Reply to Messages</b> only.\n\n"
                    "Run /status anytime to verify your connection.",
                    parse_mode=ParseMode.HTML,
                )
                return
            await message.answer(
                "This link token is invalid or expired. Please generate a fresh link "
                "from your Kifi dashboard and try again.",
                parse_mode=ParseMode.HTML,
            )
            return

        if token and self._on_link_account is None:
            await message.answer(
                "Account linking is not enabled on this bot instance yet. "
                "Please open your Kifi dashboard or run /help for setup steps.",
                parse_mode=ParseMode.HTML,
            )
            return

        await message.answer(
            "<b>Welcome to Kifi Auto-Reply!</b>\n\n"
            "To link your Telegram account, open the connection link from your "
            "Kifi dashboard (it launches this bot with <code>/start &lt;token&gt;</code>).\n\n"
            "Then connect it in <b>Telegram → Settings → Chat Automation</b> and "
            "grant <b>Reply to Messages</b> only.\n\n"
            "Use /status to check your connection or /help for full instructions.",
            parse_mode=ParseMode.HTML,
        )

    async def handle_status(self, message: Message) -> None:
        """Report whether Chat Automation and ``rights.can_reply`` are active."""
        if getattr(message.chat, "type", None) != "private":
            return

        record = await _find_owner_connection(self._connection_store, message.chat.id)
        if record is None:
            await message.answer(
                "<b>Chat Automation:</b> Not connected.\n\n"
                "Connect Kifi Auto-Reply in <b>Telegram → Settings → Chat Automation</b> "
                "and grant <b>Reply to Messages</b> only. Run /help for step-by-step instructions.",
                parse_mode=ParseMode.HTML,
            )
            return

        conn_id_safe = html.escape(record.business_connection_id)
        if not record.is_enabled:
            await message.answer(
                f"<b>Chat Automation:</b> Disconnected (<code>{conn_id_safe}</code>).\n\n"
                "Kifi will not send any replies while disconnected. You can reconnect "
                "anytime in <b>Telegram → Settings → Chat Automation</b>.",
                parse_mode=ParseMode.HTML,
            )
            return

        reply_state = "Enabled" if record.can_reply else "Disabled"
        extra = _find_sensitive_rights(record.rights)
        warning_line = ""
        if extra:
            extra_list = html.escape(", ".join(extra))
            warning_line = (
                "\n\n<b>Permission warning:</b> Extra permissions are enabled "
                f"(<code>{extra_list}</code>). Kifi never uses them — please keep "
                "only <b>Reply to Messages</b> enabled."
            )

        if not record.can_reply:
            await message.answer(
                f"<b>Chat Automation:</b> Connected (<code>{conn_id_safe}</code>)\n"
                f"<b>rights.can_reply:</b> {reply_state}\n\n"
                "Enable <b>Reply to Messages</b> in <b>Telegram → Settings → Chat Automation</b> "
                "so Kifi can respond on your behalf." + warning_line,
                parse_mode=ParseMode.HTML,
            )
            return

        await message.answer(
            f"<b>Chat Automation:</b> Active (<code>{conn_id_safe}</code>)\n"
            f"<b>rights.can_reply:</b> {reply_state}\n\n"
            "Kifi Auto-Reply is ready for your selected private 1:1 chats."
            + warning_line,
            parse_mode=ParseMode.HTML,
        )

    async def handle_help(self, message: Message) -> None:
        """Send concise setup, chat-limiting, and disconnect instructions."""
        if getattr(message.chat, "type", None) != "private":
            return

        esc_bot = self._format_escalation_bot_ref()
        await message.answer(
            "<b>Kifi Auto-Reply — Help</b>\n\n"
            "<b>1. Connect</b>\n"
            "Open <b>Telegram → Settings → Chat Automation</b>, select Kifi Auto-Reply, "
            "and grant <b>Reply to Messages</b> only.\n\n"
            "<b>2. Limit Chats</b>\n"
            "Inside Chat Automation, choose <i>Only selected chats</i> or "
            "<i>All private chats except…</i> to control which 1:1 conversations Kifi handles.\n\n"
            "<b>3. Disconnect</b>\n"
            "Open <b>Telegram → Settings → Chat Automation</b> and remove or disable "
            "Kifi Auto-Reply at any time.\n\n"
            "<b>Safety &amp; Alerts</b>\n"
            "• Private 1:1 chats only (groups and channels are ignored).\n"
            "• Kifi replies only within Telegram's 24-hour reply window and never edits "
            "your profile, stories, gifts, or Stars.\n"
            f"• Escalation alerts and pause controls go to {esc_bot}.\n\n"
            "Commands: /start · /status · /help",
            parse_mode=ParseMode.HTML,
        )

    async def handle_business_connection(
        self, connection: BusinessConnection
    ) -> BusinessConnectionRecord | None:
        """Persist connect/disconnect events from Telegram Chat Automation settings."""
        conn_id = connection.id
        owner_user_id = connection.user.id
        user_chat_id = connection.user_chat_id
        is_enabled = bool(connection.is_enabled)
        can_reply = _extract_can_reply(connection)
        rights_dict = _extract_rights_dict(connection)

        sensitive = _find_sensitive_rights(rights_dict)
        if sensitive:
            logger.warning(
                "Business connection id=%s granted extra sensitive permissions "
                "(unused by Kifi — ask user to keep only Reply to Messages): %s",
                conn_id,
                ", ".join(sensitive),
            )

        existing = await self._connection_store.get_connection(conn_id)
        workspace_id: str | None = existing.workspace_id if existing else None
        if workspace_id is None and self._resolve_owner_workspace is not None:
            workspace_id = await self._resolve_owner_workspace(
                owner_user_id, user_chat_id
            )
        if workspace_id is None:
            logger.warning(
                "Received business_connection id=%s for unmapped owner user_id=%s",
                conn_id,
                owner_user_id,
            )
            return None

        record = BusinessConnectionRecord(
            business_connection_id=conn_id,
            workspace_id=workspace_id,
            owner_user_id=owner_user_id,
            user_chat_id=user_chat_id,
            is_enabled=is_enabled,
            can_reply=can_reply,
            rights=rights_dict,
        )
        await self._connection_store.upsert_connection(record)

        if not is_enabled:
            logger.info(
                "Telegram Chat Automation connection disabled: id=%s workspace=%s",
                conn_id,
                workspace_id,
            )
        elif not can_reply:
            logger.warning(
                "Telegram Chat Automation connection id=%s (workspace=%s) missing rights.can_reply permission",
                conn_id,
                workspace_id,
            )
        else:
            logger.info(
                "Telegram Chat Automation connection active: id=%s workspace=%s owner=%s",
                conn_id,
                workspace_id,
                owner_user_id,
            )
        return record

    async def handle_business_message(
        self, message: Message
    ) -> IncomingMessageEvent | None:
        """Normalize an inbound ``business_message`` and emit to the pipeline."""
        conn_id = getattr(message, "business_connection_id", None)
        if not conn_id:
            return None

        conn = await self._connection_store.get_connection(conn_id)
        if conn is None:
            logger.warning(
                "Ignoring business_message for unknown business_connection_id=%s",
                conn_id,
            )
            return None
        if not conn.is_enabled:
            logger.info(
                "Ignoring business_message on disabled connection id=%s", conn_id
            )
            return None
        if not conn.can_reply:
            logger.warning(
                "Ignoring business_message on connection id=%s: can_reply=False",
                conn_id,
            )
            return None

        # Strictly ignore owner-sent messages to prevent self-reply loops.
        if message.from_user is not None and message.from_user.id == conn.owner_user_id:
            return None

        # Private 1:1 chats only.
        if getattr(message.chat, "type", None) != "private":
            return None

        raw_text = message.text or ""
        text = raw_text.strip()
        if not text:
            logger.info(
                "Skipping non-text business_message id=%s on connection=%s",
                message.message_id,
                conn_id,
            )
            return None

        msg_date = message.date
        if isinstance(msg_date, datetime):
            ts = (
                msg_date
                if msg_date.tzinfo is not None
                else msg_date.replace(tzinfo=UTC)
            )
        else:
            ts = datetime.now(UTC)

        reply_to = getattr(message, "reply_to_message", None)
        reply_to_id = str(reply_to.message_id) if reply_to is not None else None

        event = IncomingMessageEvent(
            workspace_id=conn.workspace_id,
            platform="telegram",
            account_id=conn_id,
            contact_id=str(message.chat.id),
            contact_name=_format_contact_name(message),
            message_id=str(message.message_id),
            text=text,
            timestamp=ts,
            reply_to_id=reply_to_id,
            raw_metadata={
                "source": "telegram_business_bot",
                "business_connection_id": conn_id,
            },
        )
        if self._on_incoming is not None:
            await self._on_incoming(event)
        return event

    def create_business_webhook_handler(
        self,
        *,
        secret_token: str | None = None,
        dedup_store: TelegramUpdateDedupStore | None = None,
        delete_webhook_on_shutdown: bool | None = None,
    ) -> TelegramWebhookHandler:
        """Build a :class:`TelegramWebhookHandler` hard-enforcing ``BUSINESS_ALLOWED_UPDATES``."""
        bot = self._get_or_create_bot()
        resolved_secret = (
            secret_token
            if secret_token is not None
            else settings.telegram_business_webhook_secret
        )
        resolved_delete = (
            delete_webhook_on_shutdown
            if delete_webhook_on_shutdown is not None
            else settings.telegram_delete_webhook_on_shutdown
        )
        return TelegramWebhookHandler(
            bot_name="business",
            bot=bot,
            dispatcher=self._dispatcher,
            secret_token=resolved_secret or "",
            allowed_updates=list(BUSINESS_ALLOWED_UPDATES),
            dedup_store=dedup_store,
            delete_webhook_on_shutdown=resolved_delete,
        )

    async def register_business_webhook(
        self,
        *,
        url: str | None = None,
        secret_token: str | None = None,
        max_connections: int | None = None,
        drop_pending_updates: bool | None = None,
        register_commands: bool = False,
    ) -> dict[str, Any]:
        """Register the Auto-Reply Bot webhook with hard-enforced ``BUSINESS_ALLOWED_UPDATES``."""
        bot = self._get_or_create_bot()
        result = await register_webhook(
            bot,
            url if url is not None else (settings.telegram_business_webhook_url or ""),
            secret_token
            if secret_token is not None
            else (settings.telegram_business_webhook_secret or ""),
            list(BUSINESS_ALLOWED_UPDATES),
            max_connections=(
                max_connections
                if max_connections is not None
                else settings.telegram_webhook_max_connections
            ),
            drop_pending_updates=(
                drop_pending_updates
                if drop_pending_updates is not None
                else settings.telegram_drop_pending_updates
            ),
        )
        if register_commands:
            try:
                await bot.set_my_commands(list(BUSINESS_BOT_COMMANDS))
            except TelegramAPIError as exc:
                logger.warning("Failed to register Kifi Auto-Reply commands: %s", exc)
        return result

    async def remove_business_webhook(
        self,
        *,
        drop_pending_updates: bool = False,
    ) -> bool:
        """Delete the Auto-Reply Bot webhook (e.g., before local polling)."""
        bot = self._get_or_create_bot()
        return await remove_webhook(bot, drop_pending_updates=drop_pending_updates)

    async def start_polling(self, *, delete_webhook_first: bool = False) -> None:
        """Start local-dev long-polling with exact commands and ``BUSINESS_ALLOWED_UPDATES``.

        Production defaults to webhook transport via
        :meth:`create_business_webhook_handler`. Never overwrites manual
        ``@BotFather`` description or about text.
        """
        bot = self._get_or_create_bot()
        if delete_webhook_first:
            await remove_webhook(bot, drop_pending_updates=False)
        try:
            await bot.set_my_commands(list(BUSINESS_BOT_COMMANDS))
        except TelegramAPIError as exc:
            logger.warning("Failed to register Kifi Auto-Reply commands: %s", exc)
        await self._dispatcher.start_polling(
            bot,
            allowed_updates=BUSINESS_ALLOWED_UPDATES,
        )

    async def stop(self) -> None:
        """Stop polling and cleanly close the underlying HTTP session."""
        try:
            await self._dispatcher.stop_polling()
        except RuntimeError:
            pass
        if self._bot is not None:
            session = getattr(self._bot, "session", None)
            if session is not None and not getattr(session, "closed", False):
                await session.close()


class TelegramBusinessSender:
    """Outbound sender using Telegram Business Bot ``business_connection_id``."""

    def __init__(
        self,
        *,
        bot: Bot | None = None,
        bot_token: str | None = None,
        typing_delay_min_s: float | None = None,
        typing_delay_max_s: float | None = None,
    ) -> None:
        """Initialize the Business Bot sender with an ``aiogram.Bot`` or token."""
        self._bot = bot
        self.bot_token = (
            bot_token if bot_token is not None else settings.telegram_business_bot_token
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

    def _get_or_create_bot(self) -> Bot:
        if self._bot is None:
            if not self.bot_token or not self.bot_token.strip():
                raise PlatformDeliveryError(
                    "TELEGRAM_BUSINESS_BOT_TOKEN must be configured"
                )
            _warn_if_shared_bot_token(self.bot_token)
            self._bot = Bot(token=self.bot_token.strip())
        return self._bot

    async def send_reply_parts(
        self,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Send reply bubbles on behalf of the owner via ``business_connection_id``.

        Automatically splits any bubble exceeding Telegram's 4,096 UTF-16 unit
        limit.

        Raises:
            MessagingWindowExpiredError: If Telegram reports an expired/invalid
                business reply window or peer restriction.
            PlatformDeliveryError: If the connection is revoked/forbidden or
                delivery fails.
        """
        chunks: list[str] = []
        for part in parts:
            if part and part.strip():
                chunks.extend(split_telegram_text(part, MAX_TELEGRAM_MESSAGE_LENGTH))

        if not chunks:
            return OutgoingReplyResult(
                platform="telegram",
                account_id=account_id,
                contact_id=contact_id,
                status="sent",
                parts_sent=0,
            )

        bot = self._get_or_create_bot()
        chat_id = int(contact_id)
        try:
            await bot.send_chat_action(
                chat_id=chat_id,
                action="typing",
                business_connection_id=account_id,
            )
        except TelegramAPIError as exc:
            logger.debug("Business typing indicator failed (ignored): %s", exc)

        sent_ids: list[str] = []
        for idx, chunk in enumerate(chunks):
            if idx > 0 and self.typing_delay_max_s > 0:
                delay = random.uniform(self.typing_delay_min_s, self.typing_delay_max_s)
                await asyncio.sleep(delay)
            try:
                sent = await bot.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    business_connection_id=account_id,
                )
                sent_ids.append(str(sent.message_id))
            except TelegramForbiddenError as exc:
                raise PlatformDeliveryError(
                    f"Telegram Business connection forbidden/revoked ({account_id}): {exc}"
                ) from exc
            except TelegramBadRequest as exc:
                msg_lower = str(exc).lower()
                if any(phrase in msg_lower for phrase in _WINDOW_ERROR_PHRASES):
                    raise MessagingWindowExpiredError(
                        f"Telegram Business reply window/peer invalid ({account_id}): {exc}"
                    ) from exc
                raise PlatformDeliveryError(
                    f"Telegram Business send failed ({account_id}): {exc}"
                ) from exc
            except TelegramAPIError as exc:
                raise PlatformDeliveryError(
                    f"Telegram Business API error ({account_id}): {exc}"
                ) from exc

        return OutgoingReplyResult(
            platform="telegram",
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=sent_ids,
            parts_sent=len(chunks),
            status="sent",
        )
