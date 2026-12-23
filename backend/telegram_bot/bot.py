"""Standalone bidirectional Telegram Escalation Bot built with aiogram v3."""

import html
import logging
from collections.abc import Awaitable, Callable
from typing import cast

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .config import settings
from .exceptions import (
    InvalidLinkTokenError,
    TelegramBotConfigError,
    TelegramDeliveryError,
)
from .schemas import (
    AccountLinkRequest,
    EscalationActionResult,
    EscalationActionType,
    EscalationAlert,
)

logger = logging.getLogger(__name__)

CALLBACK_PREFIX = "esc:"
MAX_CALLBACK_DATA_BYTES = 64
_VALID_ACTIONS: set[str] = {"approve", "edit", "take_over"}

OnLinkAccountCallback = Callable[[AccountLinkRequest], Awaitable[bool]]
OnEscalationActionCallback = Callable[[EscalationActionResult], Awaitable[None]]


class EditReplyStates(StatesGroup):
    """Finite-state machine states for editing an escalation reply."""

    waiting_for_reply = State()


def build_callback_data(action: EscalationActionType, escalation_id: str) -> str:
    """Build compact inline-button ``callback_data`` within Telegram's 64-byte limit.

    Args:
        action: Action literal (``"approve"``, ``"edit"``, or ``"take_over"``).
        escalation_id: Escalation identifier.

    Returns:
        Encoded callback payload string.

    Raises:
        ValueError: If the encoded callback payload exceeds 64 UTF-8 bytes.
    """
    payload = f"{CALLBACK_PREFIX}{action}:{escalation_id}"
    if len(payload.encode("utf-8")) > MAX_CALLBACK_DATA_BYTES:
        raise ValueError(
            f"callback_data exceeds Telegram's {MAX_CALLBACK_DATA_BYTES}-byte limit: {payload!r}"
        )
    return payload


def parse_callback_data(data: str) -> tuple[EscalationActionType, str] | None:
    """Parse an escalation inline-button callback payload.

    Args:
        data: Raw ``CallbackQuery.data`` string.

    Returns:
        Tuple of ``(action, escalation_id)`` when valid, otherwise ``None``.
    """
    if not data or not data.startswith(CALLBACK_PREFIX):
        return None
    remainder = data[len(CALLBACK_PREFIX) :]
    if ":" not in remainder:
        return None
    action, escalation_id = remainder.split(":", 1)
    if action not in _VALID_ACTIONS or not escalation_id:
        return None
    return cast(EscalationActionType, action), escalation_id


def format_escalation_alert(alert: EscalationAlert) -> str:
    """Format an :class:`EscalationAlert` as safe Telegram HTML.

    Args:
        alert: Escalation alert payload to render.

    Returns:
        Escaped HTML message string ready for Telegram delivery.
    """
    confidence_pct = round(alert.confidence * 100)
    platform_label = html.escape(alert.platform.capitalize())
    contact_label = html.escape(alert.contact_name)
    reason_label = html.escape(alert.reason)
    escalation_label = html.escape(alert.escalation_id)

    messages_block = "\n".join(
        f"• {html.escape(msg)}" for msg in alert.incoming_messages
    )

    lines = [
        "<b>⚠️ Escalation Needed</b>",
        f"<b>Platform:</b> {platform_label}",
        f"<b>From:</b> {contact_label}",
        f"<b>Confidence:</b> {confidence_pct}%",
        f"<b>Reason:</b> {reason_label}",
        "",
        "<b>Incoming message(s):</b>",
        messages_block,
    ]
    if alert.suggested_draft and alert.suggested_draft.strip():
        draft_escaped = html.escape(alert.suggested_draft.strip())
        lines.extend(
            ["", "<b>Suggested draft:</b>", f"<blockquote>{draft_escaped}</blockquote>"]
        )

    lines.extend(["", f"<i>ID: {escalation_label}</i>"])
    return "\n".join(lines)


def build_escalation_keyboard(alert: EscalationAlert) -> InlineKeyboardMarkup:
    """Build inline action buttons for an escalation alert card.

    Includes ``✅ Approve`` only when ``alert.suggested_draft`` is non-empty.

    Args:
        alert: Escalation alert payload.

    Returns:
        Configured :class:`InlineKeyboardMarkup`.
    """
    first_row: list[InlineKeyboardButton] = []
    if alert.suggested_draft and alert.suggested_draft.strip():
        first_row.append(
            InlineKeyboardButton(
                text="✅ Approve",
                callback_data=build_callback_data("approve", alert.escalation_id),
            )
        )
    first_row.append(
        InlineKeyboardButton(
            text="✏️ Edit Reply",
            callback_data=build_callback_data("edit", alert.escalation_id),
        )
    )
    second_row = [
        InlineKeyboardButton(
            text="🛑 Take Over",
            callback_data=build_callback_data("take_over", alert.escalation_id),
        )
    ]
    return InlineKeyboardMarkup(inline_keyboard=[first_row, second_row])


class TelegramEscalationBot:
    """Standalone bidirectional Telegram bot for Kifi human-in-the-loop escalations.

    Uses dependency-injected async callbacks (``on_link_account`` and
    ``on_escalation_action``) so it stays completely decoupled from FastAPI
    and PostgreSQL.

    Args:
        bot_token: Telegram Bot API token (defaults to ``TELEGRAM_BOT_TOKEN``).
        bot_username: Optional bot username without ``@`` (defaults to
            ``TELEGRAM_BOT_USERNAME``).
        on_link_account: Async callback invoked when a user sends ``/start <token>``.
            Should return ``True`` when linked or raise :class:`InvalidLinkTokenError`
            (or return ``False``) when the token is invalid/expired.
        on_escalation_action: Async callback invoked when the user approves, edits,
            or takes over an escalated conversation.
        bot: Optional pre-constructed ``aiogram.Bot`` (useful for testing).
        dispatcher: Optional pre-constructed ``aiogram.Dispatcher`` (useful for testing).
    """

    def __init__(
        self,
        *,
        bot_token: str | None = None,
        bot_username: str | None = None,
        on_link_account: OnLinkAccountCallback | None = None,
        on_escalation_action: OnEscalationActionCallback | None = None,
        bot: Bot | None = None,
        dispatcher: Dispatcher | None = None,
    ) -> None:
        """Initialize bot credentials, callbacks, router, and FSM storage."""
        self.bot_token = bot_token if bot_token is not None else settings.bot_token
        self.bot_username = (
            bot_username if bot_username is not None else settings.bot_username
        )
        self._on_link_account = on_link_account
        self._on_escalation_action = on_escalation_action
        self._bot = bot
        self._dispatcher = dispatcher or Dispatcher(storage=MemoryStorage())
        self._router = Router(name="kifi_escalation_bot")
        self._register_handlers()
        self._dispatcher.include_router(self._router)

    @property
    def dispatcher(self) -> Dispatcher:
        """Return the underlying ``aiogram.Dispatcher`` instance."""
        return self._dispatcher

    def _get_or_create_bot(self) -> Bot:
        """Return the configured ``aiogram.Bot`` instance, creating it lazily."""
        if self._bot is None:
            if not self.bot_token or not self.bot_token.strip():
                raise TelegramBotConfigError(
                    "TELEGRAM_BOT_TOKEN must be configured in the environment"
                )
            self._bot = Bot(
                token=self.bot_token.strip(),
                default=DefaultBotProperties(parse_mode=ParseMode.HTML),
            )
        return self._bot

    def _register_handlers(self) -> None:
        """Register command, inline-button callback, and FSM handlers on the router."""
        self._router.message.register(self._handle_start, CommandStart())
        self._router.message.register(self._handle_cancel, Command("cancel"))
        self._router.callback_query.register(
            self._handle_escalation_callback,
            F.data.startswith(CALLBACK_PREFIX),
        )
        self._router.message.register(
            self._handle_edit_reply_text,
            EditReplyStates.waiting_for_reply,
            F.text,
        )

    async def _handle_start(self, message: Message, command: CommandObject) -> None:
        """Handle ``/start`` and ``/start <one_time_token>`` account linking."""
        token = (command.args or "").strip()
        if not token:
            await message.answer(
                "Welcome to Kifi Escalation Bot! 👋\n"
                "To link your account, open the linking button from your Kifi dashboard."
            )
            return

        if self._on_link_account is None:
            await message.answer(
                "⚠️ Account linking is not configured on this bot instance."
            )
            return

        username = message.from_user.username if message.from_user else None
        req = AccountLinkRequest(
            token=token,
            telegram_chat_id=message.chat.id,
            telegram_username=username,
        )
        try:
            linked = await self._on_link_account(req)
        except InvalidLinkTokenError as exc:
            await message.answer(f"❌ Could not link account: {html.escape(str(exc))}")
            return
        except Exception:
            logger.exception("on_link_account callback failed")
            await message.answer(
                "⚠️ Something went wrong while linking your account. Please try again."
            )
            return

        if not linked:
            await message.answer(
                "❌ This linking token is invalid or expired. Please generate a new one in Kifi."
            )
            return

        await message.answer(
            "✅ Your Telegram account is now linked to Kifi! "
            "You will receive escalation alerts right here."
        )

    async def _handle_cancel(self, message: Message, state: FSMContext) -> None:
        """Exit reply edit mode and clear any active FSM state."""
        current_state = await state.get_state()
        if current_state is None:
            await message.answer("Nothing to cancel right now.")
            return
        await state.clear()
        await message.answer("↩️ Edit cancelled. No reply was sent.")

    async def _handle_escalation_callback(
        self,
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        """Handle inline button clicks for Approve, Edit Reply, and Take Over."""
        parsed = parse_callback_data(callback.data or "")
        if parsed is None:
            await callback.answer("Invalid escalation action.", show_alert=True)
            return

        action, escalation_id = parsed
        chat_id = (
            callback.message.chat.id
            if callback.message is not None
            else callback.from_user.id
        )

        if action == "edit":
            await state.set_state(EditReplyStates.waiting_for_reply)
            await state.update_data(escalation_id=escalation_id)
            if callback.message is not None and isinstance(callback.message, Message):
                await callback.message.answer(
                    "✏️ Type your custom reply below (Darija, Arabizi, French, English, or Arabic).\n"
                    "Send /cancel to abort."
                )
            await callback.answer("Ready for your custom reply.")
            return

        result = EscalationActionResult(
            escalation_id=escalation_id,
            action=action,
            acted_by_chat_id=chat_id,
        )
        if self._on_escalation_action is not None:
            try:
                await self._on_escalation_action(result)
            except Exception:
                logger.exception(
                    "on_escalation_action callback failed for escalation_id=%s action=%s",
                    escalation_id,
                    action,
                )
                await callback.answer(
                    "Failed to process action. Please try again.",
                    show_alert=True,
                )
                return

        if callback.message is not None and isinstance(callback.message, Message):
            status_note = (
                "\n\n✅ <b>Approved and sent.</b>"
                if action == "approve"
                else "\n\n🛑 <b>You took over.</b> Auto-reply is paused for this contact."
            )
            base_text = callback.message.html_text or callback.message.text or ""
            await callback.message.edit_text(
                f"{base_text}{status_note}",
                reply_markup=None,
            )

        await callback.answer(
            "Approved and sent!" if action == "approve" else "Auto-reply paused."
        )

    async def _handle_edit_reply_text(
        self,
        message: Message,
        state: FSMContext,
    ) -> None:
        """Capture the user's custom reply text while in edit mode."""
        reply_text = (message.text or "").strip()
        if not reply_text:
            await message.answer("Please send a non-empty text reply or /cancel.")
            return

        data = await state.get_data()
        escalation_id = data.get("escalation_id")
        if not escalation_id:
            await state.clear()
            await message.answer("Session expired. Please tap Edit Reply again.")
            return

        result = EscalationActionResult(
            escalation_id=str(escalation_id),
            action="edit",
            custom_reply_text=reply_text,
            acted_by_chat_id=message.chat.id,
        )
        if self._on_escalation_action is not None:
            try:
                await self._on_escalation_action(result)
            except Exception:
                logger.exception(
                    "on_escalation_action callback failed for edit escalation_id=%s",
                    escalation_id,
                )
                await message.answer(
                    "⚠️ Failed to deliver your custom reply. Please try again or /cancel."
                )
                return

        await state.clear()
        await message.answer("✅ Your custom reply has been sent.")

    async def send_escalation_alert(self, alert: EscalationAlert) -> int:
        """Send an interactive escalation alert card to the user's Telegram chat.

        Args:
            alert: Validated :class:`EscalationAlert` payload.

        Returns:
            Telegram ``message_id`` of the delivered alert.

        Raises:
            TelegramBotConfigError: If ``TELEGRAM_BOT_TOKEN`` is missing.
            TelegramDeliveryError: If Telegram rejects the message delivery.
        """
        bot = self._get_or_create_bot()
        text = format_escalation_alert(alert)
        keyboard = build_escalation_keyboard(alert)
        try:
            sent = await bot.send_message(
                chat_id=alert.telegram_chat_id,
                text=text,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
            return sent.message_id
        except TelegramAPIError as exc:
            raise TelegramDeliveryError(
                f"Failed to send escalation alert {alert.escalation_id}: {exc}"
            ) from exc

    async def start_polling(self) -> None:
        """Start long-polling Telegram for inbound commands and button callbacks."""
        bot = self._get_or_create_bot()
        await self._dispatcher.start_polling(bot)

    async def stop(self) -> None:
        """Stop polling (if running) and cleanly close the underlying HTTP session."""
        try:
            await self._dispatcher.stop_polling()
        except RuntimeError:
            # Raised by aiogram when polling was not started on this dispatcher.
            pass
        if self._bot is not None:
            await self._bot.session.close()
