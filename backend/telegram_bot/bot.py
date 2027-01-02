"""Standalone bidirectional Telegram Escalation Bot built with aiogram v3."""

import asyncio
import html
import logging
import re
from collections.abc import Awaitable, Callable

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .auto_reply import (
    AutoReplyControlStore,
    ContactKey,
    ControlCallbackRefs,
    format_platform_label,
    is_contact_currently_paused,
    normalize_platform,
    resolve_effective_status,
)
from .config import settings
from .controls import (
    CONTROL_CALLBACK_PREFIX,
    group_contacts_by_platform,
    render_contacts_list_view,
    render_contacts_platform_picker_view,
    render_paused_view,
    render_platform_detail_view,
    render_platforms_view,
    render_status_view,
)
from .digests import (
    GroupDigestError,
    GroupDigestProvider,
    GroupDigestRequest,
    GroupDigestSummary,
    format_daily_digest_bundle,
)
from .exceptions import (
    InvalidLinkTokenError,
    TelegramBotConfigError,
    TelegramDeliveryError,
)
from .schemas import (
    AccountLinkRequest,
    AutoReplyDecision,
    EscalationActionResult,
    EscalationActionType,
    EscalationAlert,
)
from .state import (
    EscalationRecord,
    EscalationStateStore,
    InMemoryEscalationStateStore,
)
from .webhook import (
    TelegramUpdateDedupStore,
    TelegramWebhookHandler,
    register_webhook,
    remove_webhook,
)

logger = logging.getLogger(__name__)

CALLBACK_PREFIX = "esc:"
AUTO_REPLY_CALLBACK_PREFIX = "ar:"
MAX_CALLBACK_DATA_BYTES = 64
MAX_MESSAGE_LENGTH = 4096

_ACTION_TO_CODE: dict[EscalationActionType, str] = {
    "approve": "ok",
    "edit": "ed",
    "take_over": "to",
}
_CODE_TO_ACTION: dict[str, EscalationActionType] = {
    code: action for action, code in _ACTION_TO_CODE.items()
}

OnLinkAccountCallback = Callable[[AccountLinkRequest], Awaitable[bool]]
OnEscalationActionCallback = Callable[[EscalationActionResult], Awaitable[None]]
OnAutoReplyDecisionCallback = Callable[[AutoReplyDecision], Awaitable[None]]


class EditReplyStates(StatesGroup):
    """Finite-state machine states for editing an escalation reply."""

    waiting_for_reply = State()


def _utf16_len(text: str) -> int:
    """Return length of *text* measured in UTF-16 code units (Telegram's metric)."""
    return len(text.encode("utf-16-le")) // 2


def _truncate_plain(text: str, max_utf16_units: int, suffix: str = "…") -> str:
    """Truncate plain text safely by UTF-16 code units *before* HTML escaping."""
    if _utf16_len(text) <= max_utf16_units:
        return text
    suffix_len = _utf16_len(suffix)
    budget = max(0, max_utf16_units - suffix_len)
    used = 0
    out: list[str] = []
    for ch in text:
        ch_len = _utf16_len(ch)
        if used + ch_len > budget:
            break
        out.append(ch)
        used += ch_len
    return f"{''.join(out)}{suffix}"


def _build_prefixed_callback_data(prefix: str, code: str, escalation_id: str) -> str:
    """Encode compact callback_data and enforce Telegram's 64-byte UTF-8 cap."""
    if not escalation_id or ":" in escalation_id:
        raise ValueError(f"Invalid escalation_id for callback_data: {escalation_id!r}")
    payload = f"{prefix}{code}:{escalation_id}"
    if len(payload.encode("utf-8")) > MAX_CALLBACK_DATA_BYTES:
        raise ValueError(
            f"callback_data exceeds Telegram's {MAX_CALLBACK_DATA_BYTES}-byte limit: {payload!r}"
        )
    return payload


def build_callback_data(action: EscalationActionType, escalation_id: str) -> str:
    """Build compact escalation ``callback_data`` (``esc:ok:``, ``esc:ed:``, ``esc:to:``).

    Args:
        action: Action literal (``"approve"``, ``"edit"``, or ``"take_over"``).
        escalation_id: Escalation identifier (no colons).

    Returns:
        Encoded callback payload string guaranteed to be ≤ 64 UTF-8 bytes.

    Raises:
        ValueError: If *action* is invalid, *escalation_id* contains ``:``, or the
            encoded payload exceeds 64 UTF-8 bytes.
    """
    code = _ACTION_TO_CODE.get(action)
    if code is None:
        raise ValueError(f"Unsupported escalation action: {action!r}")
    return _build_prefixed_callback_data(CALLBACK_PREFIX, code, escalation_id)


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
    code, escalation_id = remainder.split(":", 1)
    action = _CODE_TO_ACTION.get(code)
    if action is None or not escalation_id or ":" in escalation_id:
        return None
    return action, escalation_id


def build_auto_reply_callback_data(keep_auto_reply: bool, escalation_id: str) -> str:
    """Build compact auto-reply decision ``callback_data`` (``ar:on:`` / ``ar:off:``).

    Args:
        keep_auto_reply: ``True`` for continue, ``False`` for stop/pause.
        escalation_id: Escalation identifier (no colons).

    Returns:
        Encoded callback payload string guaranteed to be ≤ 64 UTF-8 bytes.
    """
    code = "on" if keep_auto_reply else "off"
    return _build_prefixed_callback_data(
        AUTO_REPLY_CALLBACK_PREFIX, code, escalation_id
    )


def parse_auto_reply_callback_data(data: str) -> tuple[bool, str] | None:
    """Parse a post-action auto-reply decision callback payload.

    Args:
        data: Raw ``CallbackQuery.data`` string.

    Returns:
        Tuple of ``(keep_auto_reply, escalation_id)`` when valid, else ``None``.
    """
    if not data or not data.startswith(AUTO_REPLY_CALLBACK_PREFIX):
        return None
    remainder = data[len(AUTO_REPLY_CALLBACK_PREFIX) :]
    if ":" not in remainder:
        return None
    code, escalation_id = remainder.split(":", 1)
    if code not in {"on", "off"} or not escalation_id or ":" in escalation_id:
        return None
    return (code == "on"), escalation_id


def format_escalation_alert(alert: EscalationAlert) -> str:
    """Format an :class:`EscalationAlert` as safe Telegram HTML within 4096 chars.

    All dynamic user/contact strings are truncated in plain text *before* HTML
    escaping so entities and HTML tags are never split mid-sequence.

    Args:
        alert: Escalation alert payload to render.

    Returns:
        Escaped HTML message string guaranteed to fit Telegram's 4096-unit limit.
    """
    confidence_pct = round(alert.confidence * 100)
    platform_label = html.escape(_truncate_plain(alert.platform.capitalize(), 64))
    contact_label = html.escape(_truncate_plain(alert.contact_name, 128))
    reason_label = html.escape(_truncate_plain(alert.reason, 400))
    escalation_label = html.escape(alert.escalation_id)

    has_draft = bool(alert.suggested_draft and alert.suggested_draft.strip())
    draft_budget = 900 if has_draft else 0
    draft_block = ""
    if has_draft and alert.suggested_draft is not None:
        draft_plain = _truncate_plain(alert.suggested_draft.strip(), draft_budget)
        draft_block = (
            f"\n\n<b>Suggested draft:</b>\n"
            f"<blockquote>{html.escape(draft_plain)}</blockquote>"
        )

    header = (
        "<b>⚠️ Escalation Needed</b>\n"
        f"<b>Platform:</b> {platform_label}\n"
        f"<b>From:</b> {contact_label}\n"
        f"<b>Confidence:</b> {confidence_pct}%\n"
        f"<b>Reason:</b> {reason_label}\n\n"
        "<b>Incoming message(s):</b>\n"
    )
    footer = f"{draft_block}\n\n<i>ID: {escalation_label}</i>"

    # Reserve generous headroom so appending a resolution status later also fits.
    messages_budget = max(
        200,
        MAX_MESSAGE_LENGTH - _utf16_len(header) - _utf16_len(footer) - 200,
    )

    rendered_msgs: list[str] = []
    used_units = 0
    total_msgs = len(alert.incoming_messages)
    for idx, raw_msg in enumerate(alert.incoming_messages):
        remaining = messages_budget - used_units
        omitted_after = total_msgs - idx - 1
        reserve_note = f"\n• <i>… (+{omitted_after + 1} more)</i>"
        if remaining <= _utf16_len(reserve_note) + 12:
            rendered_msgs.append(f"• <i>… (+{total_msgs - idx} more)</i>")
            break
        per_msg_budget = max(40, min(600, remaining - _utf16_len("• ") - 2))
        escaped_msg = html.escape(_truncate_plain(raw_msg, per_msg_budget))
        line = f"• {escaped_msg}"
        line_len = _utf16_len(line) + (1 if rendered_msgs else 0)
        if used_units + line_len > messages_budget:
            if not rendered_msgs:
                tight_plain = _truncate_plain(raw_msg, max(16, remaining // 6))
                rendered_msgs.append(f"• {html.escape(tight_plain)}")
                if omitted_after > 0:
                    rendered_msgs.append(f"• <i>… (+{omitted_after} more)</i>")
            else:
                rendered_msgs.append(f"• <i>… (+{total_msgs - idx} more)</i>")
            break
        rendered_msgs.append(line)
        used_units += line_len

    result = f"{header}{chr(10).join(rendered_msgs)}{footer}"
    # Hard safety check in case heavy HTML entity expansion exceeded 4096 UTF-16 units.
    if _utf16_len(result) > MAX_MESSAGE_LENGTH:
        safe_plain = _truncate_plain(
            "\n".join(alert.incoming_messages),
            max(
                100, (MAX_MESSAGE_LENGTH - _utf16_len(header) - _utf16_len(footer)) // 6
            ),
        )
        result = f"{header}• {html.escape(safe_plain)}{footer}"
    return result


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


def build_auto_reply_keyboard(escalation_id: str) -> InlineKeyboardMarkup:
    """Build the one-time post-action auto-reply continuation keyboard.

    Args:
        escalation_id: Escalation identifier.

    Returns:
        :class:`InlineKeyboardMarkup` with Continue and Stop buttons.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="▶️ Continue Auto-Reply",
                    callback_data=build_auto_reply_callback_data(True, escalation_id),
                ),
                InlineKeyboardButton(
                    text="⏸️ Stop Auto-Reply",
                    callback_data=build_auto_reply_callback_data(False, escalation_id),
                ),
            ]
        ]
    )


def _format_resolved_alert_text(
    base_html: str,
    status_note: str,
) -> str:
    """Append *status_note* to *base_html* while staying within 4096 UTF-16 units."""
    combined = f"{base_html}{status_note}"
    if _utf16_len(combined) <= MAX_MESSAGE_LENGTH:
        return combined
    # Fallback safely strips tags before truncating so entities/tags cannot break.
    plain_base = html.unescape(re.sub(r"<[^>]+>", "", base_html))
    available = max(64, (MAX_MESSAGE_LENGTH - _utf16_len(status_note) - 8) // 2)
    truncated = _truncate_plain(plain_base, available)
    return f"{html.escape(truncated)}{status_note}"


def _format_paused_message(contact_name: str) -> str:
    """Return the standard paused-confirmation copy for a contact."""
    contact_label = html.escape(_truncate_plain(contact_name, 128))
    return (
        f"Auto-reply is now paused for <b>{contact_label}</b>. "
        "You can re-enable it from your Kifi dashboard."
    )


class TelegramEscalationBot:
    """Standalone bidirectional Telegram bot for Kifi human-in-the-loop escalations.

    Uses dependency-injected async callbacks and an injectable
    :class:`EscalationStateStore` so it stays completely decoupled from FastAPI
    and PostgreSQL while guaranteeing strict one-time idempotency.

    Args:
        bot_token: Telegram Bot API token (defaults to ``TELEGRAM_BOT_TOKEN``).
        bot_username: Optional bot username without ``@`` (defaults to
            ``TELEGRAM_BOT_USERNAME``).
        on_link_account: Async callback invoked when a user sends ``/start <token>``.
        on_escalation_action: Async callback invoked once when the user approves,
            edits, or takes over an escalated conversation.
        on_auto_reply_decision: Async callback invoked once when the user responds
            to the post-action Continue/Stop Auto-Reply follow-up prompt.
        state_store: Injectable :class:`EscalationStateStore` (defaults to
            :class:`InMemoryEscalationStateStore`).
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
        on_auto_reply_decision: OnAutoReplyDecisionCallback | None = None,
        state_store: EscalationStateStore | None = None,
        control_store: AutoReplyControlStore | None = None,
        digest_provider: GroupDigestProvider | None = None,
        bot: Bot | None = None,
        dispatcher: Dispatcher | None = None,
    ) -> None:
        """Initialize bot credentials, callbacks, state store, locks, and FSM."""
        self.bot_token = bot_token if bot_token is not None else settings.bot_token
        self.bot_username = (
            bot_username if bot_username is not None else settings.bot_username
        )
        self._on_link_account = on_link_account
        self._on_escalation_action = on_escalation_action
        self._on_auto_reply_decision = on_auto_reply_decision
        self._state_store: EscalationStateStore = (
            state_store if state_store is not None else InMemoryEscalationStateStore()
        )
        self._control_store = control_store
        self._digest_provider = digest_provider
        self._callback_refs = ControlCallbackRefs()
        self._locks: dict[str, asyncio.Lock] = {}
        self._bot = bot
        self._dispatcher = dispatcher or Dispatcher(storage=MemoryStorage())
        self._router = Router(name="kifi_escalation_bot")
        self._register_handlers()
        self._dispatcher.include_router(self._router)

    @property
    def dispatcher(self) -> Dispatcher:
        """Return the underlying ``aiogram.Dispatcher`` instance."""
        return self._dispatcher

    @property
    def state_store(self) -> EscalationStateStore:
        """Return the configured :class:`EscalationStateStore`."""
        return self._state_store

    @property
    def control_store(self) -> AutoReplyControlStore | None:
        """Return the configured :class:`AutoReplyControlStore`, if any."""
        return self._control_store

    @property
    def callback_refs(self) -> ControlCallbackRefs:
        """Return the bounded short-ID registry used for control inline buttons."""
        return self._callback_refs

    def _get_lock(self, escalation_id: str) -> asyncio.Lock:
        """Return a per-escalation ``asyncio.Lock`` serializing concurrent taps."""
        lock = self._locks.get(escalation_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[escalation_id] = lock
        return lock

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
        """Register command, inline-button callback, and FSM handlers on the router.

        Control slash commands are registered *before* ``EditReplyStates`` so an
        active edit prompt never intercepts ``/status``, ``/contacts``, etc.
        """
        self._router.message.register(self._handle_start, CommandStart())
        self._router.message.register(self._handle_cancel, Command("cancel"))
        self._router.message.register(self._handle_status, Command("status"))
        self._router.message.register(self._handle_pause_all, Command("pause_all"))
        self._router.message.register(self._handle_resume_all, Command("resume_all"))
        self._router.message.register(self._handle_platforms, Command("platforms"))
        self._router.message.register(self._handle_pause_platform, Command("pause"))
        self._router.message.register(self._handle_resume_platform, Command("resume"))
        self._router.message.register(self._handle_contacts, Command("contacts"))
        self._router.message.register(self._handle_paused, Command("paused"))
        self._router.message.register(self._handle_summarize, Command("summarize"))
        self._router.callback_query.register(
            self._handle_escalation_callback,
            F.data.startswith(CALLBACK_PREFIX),
        )
        self._router.callback_query.register(
            self._handle_auto_reply_callback,
            F.data.startswith(AUTO_REPLY_CALLBACK_PREFIX),
        )
        self._router.callback_query.register(
            self._handle_control_callback,
            F.data.startswith(CONTROL_CALLBACK_PREFIX),
        )
        self._router.message.register(
            self._handle_edit_reply_text,
            EditReplyStates.waiting_for_reply,
            F.text,
        )
        self._router.message.register(
            self._handle_edit_reply_non_text,
            EditReplyStates.waiting_for_reply,
        )

    async def _safe_answer_callback(
        self,
        callback: CallbackQuery,
        text: str,
        *,
        show_alert: bool = False,
    ) -> None:
        """Answer a Telegram callback query without crashing if already expired."""
        try:
            await callback.answer(text, show_alert=show_alert)
        except TelegramAPIError as exc:
            logger.debug("Ignoring callback.answer error: %s", exc)

    async def _safe_edit_message(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
        fallback_message: Message | None = None,
    ) -> None:
        """Edit a Telegram message and suppress benign ``message is not modified`` errors."""
        try:
            if self._bot is not None:
                await self._bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode=ParseMode.HTML,
                )
            elif fallback_message is not None:
                await fallback_message.edit_text(
                    text,
                    reply_markup=reply_markup,
                    parse_mode=ParseMode.HTML,
                )
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                logger.debug("Ignoring benign Telegram 'message is not modified' error")
                return
            raise TelegramDeliveryError(
                f"Failed to edit message {message_id} in chat {chat_id}: {exc}"
            ) from exc
        except TelegramAPIError as exc:
            raise TelegramDeliveryError(
                f"Failed to edit message {message_id} in chat {chat_id}: {exc}"
            ) from exc

    async def _send_auto_reply_prompt(self, record: EscalationRecord) -> int | None:
        """Send the one-time Continue/Stop Auto-Reply prompt after Approve or Edit."""
        if self._bot is None:
            return None
        contact_label = html.escape(_truncate_plain(record.contact_name, 128))
        prompt_text = (
            f"Reply sent to <b>{contact_label}</b>. "
            "Should Kifi keep auto-replying to future messages from this contact?"
        )
        keyboard = build_auto_reply_keyboard(record.escalation_id)
        try:
            sent = await self._bot.send_message(
                chat_id=record.owner_chat_id,
                text=prompt_text,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
            record.auto_reply_message_id = sent.message_id
            await self._state_store.update(record)
            return sent.message_id
        except TelegramAPIError as exc:
            logger.warning(
                "Failed to send auto-reply prompt for escalation_id=%s: %s",
                record.escalation_id,
                exc,
            )
            return None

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
                "❌ This linking token is invalid or expired. "
                "Please generate a new one in Kifi."
            )
            return

        await message.answer(
            "✅ Your Telegram account is now linked to Kifi! "
            "You will receive escalation alerts right here."
        )

    async def _handle_cancel(self, message: Message, state: FSMContext) -> None:
        """Exit reply edit mode and restore the escalation to ``pending``."""
        current_state = await state.get_state()
        if current_state is None:
            await message.answer("Nothing to cancel right now.")
            return

        data = await state.get_data()
        escalation_id = data.get("escalation_id")
        await state.clear()

        if escalation_id:
            lock = self._get_lock(str(escalation_id))
            async with lock:
                record = await self._state_store.get(str(escalation_id))
                if (
                    record is not None
                    and record.owner_chat_id == message.chat.id
                    and record.status == "editing"
                ):
                    record.status = "pending"
                    await self._state_store.update(record)

        await message.answer(
            "↩️ Edit cancelled. No reply was sent — you can still choose an action on the alert above."
        )

    async def _handle_escalation_callback(
        self,
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        """Handle inline button clicks for Approve, Edit Reply, and Take Over."""
        parsed = parse_callback_data(callback.data or "")
        if parsed is None:
            await self._safe_answer_callback(
                callback, "Invalid escalation action.", show_alert=True
            )
            return

        action, escalation_id = parsed
        actor_chat_id = (
            callback.message.chat.id
            if callback.message is not None
            else callback.from_user.id
        )

        lock = self._get_lock(escalation_id)
        async with lock:
            record = await self._state_store.get(escalation_id)
            if record is None:
                await self._safe_answer_callback(
                    callback,
                    "This escalation was not found or has expired.",
                    show_alert=True,
                )
                return

            if record.owner_chat_id != actor_chat_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to act on this escalation.",
                    show_alert=True,
                )
                return

            if record.status == "resolved":
                await state.clear()
                await self._safe_answer_callback(
                    callback,
                    "This escalation has already been handled.",
                    show_alert=True,
                )
                return

            if action == "edit":
                # Release any previously edited (unresolved) alert back to pending.
                prev_data = await state.get_data()
                prev_id = prev_data.get("escalation_id")
                if prev_id and str(prev_id) != escalation_id:
                    prev_record = await self._state_store.get(str(prev_id))
                    if (
                        prev_record is not None
                        and prev_record.owner_chat_id == actor_chat_id
                        and prev_record.status == "editing"
                    ):
                        prev_record.status = "pending"
                        await self._state_store.update(prev_record)

                record.status = "editing"
                await self._state_store.update(record)
                await state.set_state(EditReplyStates.waiting_for_reply)
                await state.update_data(
                    escalation_id=escalation_id,
                    alert_chat_id=record.alert_chat_id,
                    alert_message_id=record.alert_message_id,
                )
                await self._safe_answer_callback(
                    callback, "Ready for your custom reply."
                )
                if callback.message is not None and isinstance(
                    callback.message, Message
                ):
                    await callback.message.answer(
                        "✏️ Type your custom reply below (Darija, Arabizi, French, English, or Arabic).\n"
                        "Send /cancel to abort."
                    )
                return

            # Action is 'approve' or 'take_over'.
            # Clear any active Edit FSM state first (handles switching Edit -> Approve/Take Over).
            current_fsm = await state.get_state()
            if current_fsm is not None:
                fsm_data = await state.get_data()
                active_edit_id = fsm_data.get("escalation_id")
                if active_edit_id and str(active_edit_id) != escalation_id:
                    other_record = await self._state_store.get(str(active_edit_id))
                    if (
                        other_record is not None
                        and other_record.owner_chat_id == actor_chat_id
                        and other_record.status == "editing"
                    ):
                        other_record.status = "pending"
                        await self._state_store.update(other_record)
                await state.clear()

            result = EscalationActionResult(
                escalation_id=escalation_id,
                action=action,
                acted_by_chat_id=actor_chat_id,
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
                    if record.status == "editing":
                        record.status = "pending"
                        await self._state_store.update(record)
                    await self._safe_answer_callback(
                        callback,
                        "Failed to process action. Please try again.",
                        show_alert=True,
                    )
                    return

            record.status = "resolved"
            record.resolved_action = action
            await self._state_store.update(record)
            if action == "take_over" and self._control_store is not None:
                await self._control_store.set_contact_status(
                    ContactKey(
                        workspace_id=record.workspace_id,
                        platform=record.platform,
                        contact_id=record.contact_id,
                    ),
                    "paused_manual",
                )
                logger.info(
                    "Take Over paused contact (%s, %s, %s)",
                    record.workspace_id,
                    record.platform,
                    record.contact_id,
                )

            await self._safe_answer_callback(
                callback,
                "Approved and sent!" if action == "approve" else "Auto-reply paused.",
            )

            fallback_msg = (
                callback.message if isinstance(callback.message, Message) else None
            )
            if action == "approve":
                status_note = "\n\n✅ <b>Approved &amp; sent.</b>"
            else:
                status_note = f"\n\n🛑 <b>Taken over</b> — {_format_paused_message(record.contact_name)}"
            updated_text = _format_resolved_alert_text(
                record.alert_html_text, status_note
            )
            try:
                await self._safe_edit_message(
                    chat_id=record.alert_chat_id,
                    message_id=record.alert_message_id,
                    text=updated_text,
                    reply_markup=None,
                    fallback_message=fallback_msg,
                )
            except TelegramDeliveryError as exc:
                logger.warning(
                    "Could not update resolved alert %s: %s", escalation_id, exc
                )

            if action == "approve":
                await self._send_auto_reply_prompt(record)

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

        escalation_id_str = str(escalation_id)
        alert_chat_id = data.get("alert_chat_id")
        alert_message_id = data.get("alert_message_id")

        lock = self._get_lock(escalation_id_str)
        async with lock:
            record = await self._state_store.get(escalation_id_str)
            if record is None:
                await state.clear()
                await message.answer("⚠️ This escalation was not found or has expired.")
                return

            if record.owner_chat_id != message.chat.id:
                await state.clear()
                await message.answer(
                    "⛔ You are not authorized to reply to this escalation."
                )
                return

            if record.status == "resolved":
                await state.clear()
                await message.answer("This escalation has already been handled.")
                return

            # Clear FSM state atomically before executing callback to stop replays.
            await state.clear()

            result = EscalationActionResult(
                escalation_id=escalation_id_str,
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
                        escalation_id_str,
                    )
                    record.status = "editing"
                    await self._state_store.update(record)
                    await state.set_state(EditReplyStates.waiting_for_reply)
                    await state.update_data(
                        escalation_id=escalation_id_str,
                        alert_chat_id=record.alert_chat_id,
                        alert_message_id=record.alert_message_id,
                    )
                    await message.answer(
                        "⚠️ Failed to deliver your custom reply. Please try again or /cancel."
                    )
                    return

            record.status = "resolved"
            record.resolved_action = "edit"
            record.custom_reply_text = reply_text
            await self._state_store.update(record)

            target_chat_id = (
                int(alert_chat_id)
                if alert_chat_id is not None
                else record.alert_chat_id
            )
            target_msg_id = (
                int(alert_message_id)
                if alert_message_id is not None
                else record.alert_message_id
            )
            preview = html.escape(_truncate_plain(reply_text, 400))
            status_note = f'\n\n✏️ <b>Custom reply sent:</b> "{preview}"'
            updated_text = _format_resolved_alert_text(
                record.alert_html_text, status_note
            )
            try:
                await self._safe_edit_message(
                    chat_id=target_chat_id,
                    message_id=target_msg_id,
                    text=updated_text,
                    reply_markup=None,
                )
            except TelegramDeliveryError as exc:
                logger.warning(
                    "Could not strip buttons on edited alert %s: %s",
                    escalation_id_str,
                    exc,
                )

            await message.answer("✅ Your custom reply has been sent.")
            await self._send_auto_reply_prompt(record)

    async def _handle_edit_reply_non_text(self, message: Message) -> None:
        """Prompt for plain text when a sticker/photo/voice arrives in edit mode."""
        await message.answer(
            "Please send your custom reply as plain text, or send /cancel to abort."
        )

    async def _handle_auto_reply_callback(self, callback: CallbackQuery) -> None:
        """Handle one-time Continue/Stop Auto-Reply follow-up button clicks."""
        parsed = parse_auto_reply_callback_data(callback.data or "")
        if parsed is None:
            await self._safe_answer_callback(
                callback, "Invalid auto-reply option.", show_alert=True
            )
            return

        keep_auto_reply, escalation_id = parsed
        actor_chat_id = (
            callback.message.chat.id
            if callback.message is not None
            else callback.from_user.id
        )

        lock = self._get_lock(escalation_id)
        async with lock:
            record = await self._state_store.get(escalation_id)
            if record is None:
                await self._safe_answer_callback(
                    callback,
                    "This escalation was not found or has expired.",
                    show_alert=True,
                )
                return

            if record.owner_chat_id != actor_chat_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to act on this escalation.",
                    show_alert=True,
                )
                return

            if record.auto_reply_decided:
                await self._safe_answer_callback(
                    callback,
                    "Your auto-reply choice has already been recorded.",
                    show_alert=True,
                )
                return

            decision = AutoReplyDecision(
                escalation_id=escalation_id,
                workspace_id=record.workspace_id,
                platform=record.platform,
                contact_id=record.contact_id,
                keep_auto_reply=keep_auto_reply,
                acted_by_chat_id=actor_chat_id,
            )
            if self._on_auto_reply_decision is not None:
                try:
                    await self._on_auto_reply_decision(decision)
                except Exception:
                    logger.exception(
                        "on_auto_reply_decision failed for escalation_id=%s",
                        escalation_id,
                    )
                    await self._safe_answer_callback(
                        callback,
                        "Failed to update auto-reply setting. Please try again.",
                        show_alert=True,
                    )
                    return

            record.auto_reply_decided = True
            record.auto_reply_keep = keep_auto_reply
            await self._state_store.update(record)
            if self._control_store is not None:
                next_contact_status = "active" if keep_auto_reply else "paused_manual"
                await self._control_store.set_contact_status(
                    ContactKey(
                        workspace_id=record.workspace_id,
                        platform=record.platform,
                        contact_id=record.contact_id,
                    ),
                    next_contact_status,
                )
                logger.info(
                    "Post-action auto-reply set (%s, %s, %s) -> %s",
                    record.workspace_id,
                    record.platform,
                    record.contact_id,
                    next_contact_status,
                )

            await self._safe_answer_callback(
                callback,
                "Auto-reply stays active." if keep_auto_reply else "Auto-reply paused.",
            )

            contact_label = html.escape(_truncate_plain(record.contact_name, 128))
            final_text = (
                f"▶️ Auto-reply will stay <b>active</b> for <b>{contact_label}</b>."
                if keep_auto_reply
                else _format_paused_message(record.contact_name)
            )
            fallback_msg = (
                callback.message if isinstance(callback.message, Message) else None
            )
            target_chat_id = (
                callback.message.chat.id
                if callback.message is not None
                else record.owner_chat_id
            )
            target_msg_id = (
                callback.message.message_id
                if isinstance(callback.message, Message)
                else (record.auto_reply_message_id or 0)
            )
            try:
                await self._safe_edit_message(
                    chat_id=target_chat_id,
                    message_id=target_msg_id,
                    text=final_text,
                    reply_markup=None,
                    fallback_message=fallback_msg,
                )
            except TelegramDeliveryError as exc:
                logger.warning(
                    "Could not update auto-reply prompt for %s: %s",
                    escalation_id,
                    exc,
                )

    async def send_escalation_alert(self, alert: EscalationAlert) -> int:
        """Send an interactive escalation alert card and register its state.

        Args:
            alert: Validated :class:`EscalationAlert` payload.

        Returns:
            Telegram ``message_id`` of the delivered alert.

        Raises:
            TelegramBotConfigError: If ``TELEGRAM_BOT_TOKEN`` is missing or blank.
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
        except TelegramAPIError as exc:
            raise TelegramDeliveryError(
                f"Failed to send escalation alert {alert.escalation_id}: {exc}"
            ) from exc

        record = EscalationRecord(
            escalation_id=alert.escalation_id,
            workspace_id=alert.workspace_id,
            platform=alert.platform,
            contact_id=alert.contact_id,
            contact_name=alert.contact_name,
            owner_chat_id=alert.telegram_chat_id,
            alert_chat_id=alert.telegram_chat_id,
            alert_message_id=sent.message_id,
            alert_html_text=text,
            status="pending",
        )
        await self._state_store.save(record)
        return sent.message_id

    async def _require_workspace_for_message(self, message: Message) -> str | None:
        """Authorize a control command sender via ``control_store``."""
        if self._control_store is None:
            await message.answer(
                "⚠️ Auto-reply controls are not configured on this bot instance."
            )
            return None
        workspace_id = await self._control_store.resolve_workspace_by_chat_id(
            message.chat.id
        )
        if not workspace_id:
            await message.answer(
                "🔒 Your Telegram account is not linked to a Kifi workspace yet.\n"
                "Connect Telegram from your Kifi dashboard first."
            )
            return None
        return workspace_id

    async def _require_workspace_for_callback(
        self, callback: CallbackQuery
    ) -> str | None:
        """Authorize a control inline-button tap via ``control_store``."""
        if self._control_store is None:
            await self._safe_answer_callback(
                callback,
                "Auto-reply controls are not configured.",
                show_alert=True,
            )
            return None
        chat_id = (
            callback.message.chat.id
            if callback.message is not None
            else callback.from_user.id
        )
        workspace_id = await self._control_store.resolve_workspace_by_chat_id(chat_id)
        if not workspace_id:
            await self._safe_answer_callback(
                callback,
                "Link your Telegram account in Kifi first.",
                show_alert=True,
            )
            return None
        return workspace_id

    async def _handle_status(self, message: Message) -> None:
        """Show global, per-platform, and paused-contact auto-reply overview."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        overview = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_status_view(overview, self._callback_refs)
        await message.answer(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)

    async def _handle_pause_all(self, message: Message) -> None:
        """Pause auto-replies globally without altering platform/contact rows."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        await self._control_store.set_global_paused(workspace_id, True)
        logger.info("Command /pause_all workspace=%s -> paused=True", workspace_id)
        overview = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_status_view(overview, self._callback_refs)
        await message.answer(
            "⏸️ <b>All auto-replies paused globally.</b>\n"
            "<i>Your individual platform and contact settings are preserved underneath.</i>\n\n"
            f"{text}",
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )

    async def _handle_resume_all(self, message: Message) -> None:
        """Resume global auto-replies while preserving platform/contact pauses."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        await self._control_store.set_global_paused(workspace_id, False)
        logger.info("Command /resume_all workspace=%s -> paused=False", workspace_id)
        overview = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_status_view(overview, self._callback_refs)
        await message.answer(
            "▶️ <b>Global auto-reply resumed.</b>\n"
            "<i>Note: any individually paused platforms or contacts remain paused until resumed.</i>\n\n"
            f"{text}",
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )

    async def _handle_platforms(self, message: Message) -> None:
        """Show connected platforms and their current ON/OFF states."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        overview = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_platforms_view(overview, self._callback_refs)
        await message.answer(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)

    async def _handle_platform_command(
        self,
        message: Message,
        command: CommandObject,
        *,
        paused: bool,
    ) -> None:
        """Handle ``/pause <platform>`` and ``/resume <platform>`` shortcuts."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        overview = await self._control_store.get_overview(workspace_id)
        valid_platforms = sorted(group_contacts_by_platform(overview).keys())
        raw_arg = (command.args or "").strip()
        cmd_name = "pause" if paused else "resume"
        if not raw_arg:
            options = ", ".join(valid_platforms) if valid_platforms else "none"
            await message.answer(
                f"Usage: <code>/{cmd_name} &lt;platform&gt;</code>\n"
                f"Available platforms: <code>{html.escape(options)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        norm = normalize_platform(raw_arg)
        if norm not in valid_platforms:
            options = ", ".join(valid_platforms) if valid_platforms else "none"
            await message.answer(
                f"❌ Unknown platform <code>{html.escape(raw_arg)}</code>.\n"
                f"Available platforms: <code>{html.escape(options)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        await self._control_store.set_platform_paused(workspace_id, norm, paused)
        logger.info(
            "Command /%s workspace=%s platform=%s -> paused=%s",
            cmd_name,
            workspace_id,
            norm,
            paused,
        )
        updated = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_platform_detail_view(updated, norm, self._callback_refs)
        verb = "paused" if paused else "resumed"
        await message.answer(
            f"{'⏸️' if paused else '▶️'} <b>{html.escape(format_platform_label(norm))} {verb}.</b>\n\n{text}",
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )

    async def _handle_pause_platform(
        self, message: Message, command: CommandObject
    ) -> None:
        """Pause auto-replies for a single platform via ``/pause <platform>``."""
        await self._handle_platform_command(message, command, paused=True)

    async def _handle_resume_platform(
        self, message: Message, command: CommandObject
    ) -> None:
        """Resume auto-replies for a single platform via ``/resume <platform>``."""
        await self._handle_platform_command(message, command, paused=False)

    async def _handle_summarize(
        self, message: Message, command: CommandObject
    ) -> None:
        """Generate on-demand group chat digests via ``/summarize [hours] [platform]``."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None:
            return
        if self._digest_provider is None:
            await message.answer(
                "⚠️ Group chat summarizer is not configured on this bot instance yet."
            )
            return

        hours = 24
        platform: str | None = None
        tokens = (command.args or "").split()
        for tok in tokens:
            if tok.isdigit():
                parsed_hours = int(tok)
                if not 1 <= parsed_hours <= 168:
                    await message.answer(
                        "Usage: <code>/summarize [hours 1-168] [platform]</code>",
                        parse_mode=ParseMode.HTML,
                    )
                    return
                hours = parsed_hours
            elif tok.isalpha():
                platform = normalize_platform(tok)
            else:
                await message.answer(
                    "Usage: <code>/summarize [hours 1-168] [platform]</code>",
                    parse_mode=ParseMode.HTML,
                )
                return

        try:
            summaries = await self._digest_provider.generate_digests(
                GroupDigestRequest(
                    workspace_id=workspace_id,
                    hours=hours,
                    platform=platform,
                )
            )
        except GroupDigestError as exc:
            logger.warning(
                "Digest generation failed workspace=%s: %s", workspace_id, exc
            )
            await message.answer(
                "⚠️ Could not summarize group messages right now. Please try again later."
            )
            return

        if not summaries:
            await message.answer(
                f"📭 No unread group messages found in the last <b>{hours}h</b>.",
                parse_mode=ParseMode.HTML,
            )
            return

        for chunk in format_daily_digest_bundle(summaries):
            await message.answer(chunk, parse_mode=ParseMode.HTML)

    async def send_daily_digest(
        self,
        telegram_chat_id: int,
        summaries: list[GroupDigestSummary],
    ) -> list[int]:
        """Deliver scheduled daily group digests to a user's linked Telegram chat."""
        if not summaries:
            return []
        bot = self._get_or_create_bot()
        sent_ids: list[int] = []
        for chunk in format_daily_digest_bundle(summaries):
            try:
                sent = await bot.send_message(
                    chat_id=telegram_chat_id,
                    text=chunk,
                    parse_mode=ParseMode.HTML,
                )
            except TelegramAPIError as exc:
                raise TelegramDeliveryError(
                    f"Failed to send daily digest to Telegram chat {telegram_chat_id}: {exc}"
                ) from exc
            sent_ids.append(sent.message_id)
        return sent_ids

    async def deliver_daily_digest_for_workspace(
        self,
        workspace_id: str,
        telegram_chat_id: int,
        *,
        hours: int = 24,
    ) -> list[int]:
        """Generate and deliver daily group digests for *workspace_id*."""
        if self._digest_provider is None:
            return []
        summaries = await self._digest_provider.generate_digests(
            GroupDigestRequest(workspace_id=workspace_id, hours=hours)
        )
        return await self.send_daily_digest(telegram_chat_id, summaries)

    async def _handle_contacts(self, message: Message, command: CommandObject) -> None:
        """Show platform picker or paginated contacts list for ``/contacts [platform]``."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        overview = await self._control_store.get_overview(workspace_id)
        raw_arg = (command.args or "").strip()
        if not raw_arg:
            text, keyboard = render_contacts_platform_picker_view(
                overview, self._callback_refs
            )
            await message.answer(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)
            return

        valid_platforms = sorted(group_contacts_by_platform(overview).keys())
        norm = normalize_platform(raw_arg)
        if norm not in valid_platforms:
            options = ", ".join(valid_platforms) if valid_platforms else "none"
            await message.answer(
                f"❌ Unknown platform <code>{html.escape(raw_arg)}</code>.\n"
                f"Available platforms: <code>{html.escape(options)}</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        text, keyboard = render_contacts_list_view(
            overview, norm, 0, self._callback_refs
        )
        await message.answer(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)

    async def _handle_paused(self, message: Message) -> None:
        """List all individually paused contacts grouped by platform."""
        workspace_id = await self._require_workspace_for_message(message)
        if workspace_id is None or self._control_store is None:
            return
        overview = await self._control_store.get_overview(workspace_id)
        text, keyboard = render_paused_view(overview, self._callback_refs)
        await message.answer(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)

    async def _render_control_update(
        self,
        callback: CallbackQuery,
        text: str,
        keyboard: InlineKeyboardMarkup,
        toast: str,
    ) -> None:
        """Answer callback promptly and edit the control menu in place."""
        await self._safe_answer_callback(callback, toast)
        if callback.message is None or not isinstance(callback.message, Message):
            return
        try:
            await self._safe_edit_message(
                chat_id=callback.message.chat.id,
                message_id=callback.message.message_id,
                text=text,
                reply_markup=keyboard,
                fallback_message=callback.message,
            )
        except TelegramDeliveryError as exc:
            logger.warning("Could not update control menu message: %s", exc)

    async def _resolve_platform_ref_with_recovery(
        self, workspace_id: str, ref: str
    ) -> tuple[str, str] | None:
        """Resolve platform ref or re-hydrate refs for *workspace_id* on cache miss."""
        resolved = self._callback_refs.resolve_platform_ref(ref)
        if resolved is None and self._control_store is not None:
            overview = await self._control_store.get_overview(workspace_id)
            self._callback_refs.warm_from_overview(overview)
            resolved = self._callback_refs.resolve_platform_ref(ref)
        return resolved

    async def _resolve_contact_ref_with_recovery(
        self, workspace_id: str, ref: str
    ) -> ContactKey | None:
        """Resolve contact ref or re-hydrate refs for *workspace_id* on cache miss."""
        resolved = self._callback_refs.resolve_contact_ref(ref)
        if resolved is None and self._control_store is not None:
            overview = await self._control_store.get_overview(workspace_id)
            self._callback_refs.warm_from_overview(overview)
            resolved = self._callback_refs.resolve_contact_ref(ref)
        return resolved

    async def _handle_control_callback(self, callback: CallbackQuery) -> None:
        """Handle all ``ctrl:`` inline-menu actions with strict workspace isolation."""
        workspace_id = await self._require_workspace_for_callback(callback)
        if workspace_id is None or self._control_store is None:
            return

        data = callback.data or ""
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "no":
            await self._safe_answer_callback(callback, "")
            return

        if action == "st":
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_status_view(overview, self._callback_refs)
            await self._render_control_update(callback, text, kb, "Status refreshed.")
            return

        if action == "gl" and len(parts) == 3 and parts[2] in {"0", "1"}:
            pause = parts[2] == "1"
            await self._control_store.set_global_paused(workspace_id, pause)
            logger.info(
                "Button ctrl:gl workspace=%s -> global_paused=%s",
                workspace_id,
                pause,
            )
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_status_view(overview, self._callback_refs)
            toast = (
                "All auto-replies paused."
                if pause
                else "Global resumed (paused platforms/contacts stay paused)."
            )
            await self._render_control_update(callback, text, kb, toast)
            return

        if action == "pls":
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_platforms_view(overview, self._callback_refs)
            await self._render_control_update(callback, text, kb, "Platforms")
            return

        if action == "pl" and len(parts) == 3:
            resolved = await self._resolve_platform_ref_with_recovery(
                workspace_id, parts[2]
            )
            if resolved is None:
                await self._safe_answer_callback(
                    callback,
                    "Menu expired — run /platforms again.",
                    show_alert=True,
                )
                return
            ref_ws, platform = resolved
            if ref_ws != workspace_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to manage this workspace.",
                    show_alert=True,
                )
                return
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_platform_detail_view(
                overview, platform, self._callback_refs
            )
            await self._render_control_update(
                callback, text, kb, format_platform_label(platform)
            )
            return

        if action == "pt" and len(parts) == 4 and parts[3] in {"0", "1"}:
            resolved = await self._resolve_platform_ref_with_recovery(
                workspace_id, parts[2]
            )
            if resolved is None:
                await self._safe_answer_callback(
                    callback,
                    "Menu expired — run /platforms again.",
                    show_alert=True,
                )
                return
            ref_ws, platform = resolved
            if ref_ws != workspace_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to manage this workspace.",
                    show_alert=True,
                )
                return
            pause = parts[3] == "1"
            await self._control_store.set_platform_paused(workspace_id, platform, pause)
            logger.info(
                "Button ctrl:pt workspace=%s platform=%s -> paused=%s",
                workspace_id,
                platform,
                pause,
            )
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_platform_detail_view(
                overview, platform, self._callback_refs
            )
            verb = "paused" if pause else "resumed"
            toast = f"{format_platform_label(platform)} {verb}."
            if not pause and overview.global_paused:
                toast += " (Global pause still ON)"
            await self._render_control_update(callback, text, kb, toast)
            return

        if action == "cp":
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_contacts_platform_picker_view(
                overview, self._callback_refs
            )
            await self._render_control_update(callback, text, kb, "Select a platform.")
            return

        if action == "cl" and len(parts) == 4:
            resolved = await self._resolve_platform_ref_with_recovery(
                workspace_id, parts[2]
            )
            if resolved is None:
                await self._safe_answer_callback(
                    callback,
                    "Menu expired — run /contacts again.",
                    show_alert=True,
                )
                return
            ref_ws, platform = resolved
            if ref_ws != workspace_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to manage this workspace.",
                    show_alert=True,
                )
                return
            try:
                page = int(parts[3])
            except ValueError:
                page = 0
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_contacts_list_view(
                overview, platform, page, self._callback_refs
            )
            await self._render_control_update(
                callback, text, kb, format_platform_label(platform)
            )
            return

        if action == "ct" and len(parts) == 4:
            contact_key = await self._resolve_contact_ref_with_recovery(
                workspace_id, parts[2]
            )
            if contact_key is None:
                await self._safe_answer_callback(
                    callback,
                    "Menu expired — run /contacts again.",
                    show_alert=True,
                )
                return
            if contact_key.workspace_id != workspace_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to manage this contact.",
                    show_alert=True,
                )
                return
            try:
                page = int(parts[3])
            except ValueError:
                page = 0

            before = await self._control_store.get_overview(workspace_id)
            existing = next(
                (
                    c
                    for c in before.contacts
                    if c.key.as_tuple() == contact_key.as_tuple()
                ),
                None,
            )
            next_status = (
                "active"
                if (existing is not None and is_contact_currently_paused(existing))
                else "paused_manual"
            )
            updated_contact = await self._control_store.set_contact_status(
                contact_key, next_status
            )
            logger.info(
                "Button ctrl:ct (%s, %s, %s) -> %s",
                contact_key.workspace_id,
                contact_key.platform,
                contact_key.contact_id,
                next_status,
            )
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_contacts_list_view(
                overview, contact_key.platform, page, self._callback_refs
            )
            plat_label = format_platform_label(contact_key.platform)
            if next_status == "paused_manual":
                toast = f"{updated_contact.display_name} ({plat_label}) paused."
            else:
                decision = resolve_effective_status(
                    global_paused=overview.global_paused,
                    platform_paused=overview.platform_paused,
                    platform=contact_key.platform,
                    contact=updated_contact,
                )
                if decision.reason == "global_paused":
                    toast = (
                        f"{updated_contact.display_name} ({plat_label}) active, "
                        "but blocked by global pause."
                    )
                elif decision.reason == "platform_paused":
                    toast = (
                        f"{updated_contact.display_name} ({plat_label}) active, "
                        f"but {plat_label} is paused."
                    )
                else:
                    toast = f"{updated_contact.display_name} ({plat_label}) active."
            await self._render_control_update(callback, text, kb, toast)
            return

        if action == "pd":
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_paused_view(overview, self._callback_refs)
            await self._render_control_update(callback, text, kb, "Paused contacts")
            return

        if action == "pr" and len(parts) == 3:
            contact_key = await self._resolve_contact_ref_with_recovery(
                workspace_id, parts[2]
            )
            if contact_key is None:
                await self._safe_answer_callback(
                    callback,
                    "Menu expired — run /paused again.",
                    show_alert=True,
                )
                return
            if contact_key.workspace_id != workspace_id:
                await self._safe_answer_callback(
                    callback,
                    "You are not authorized to manage this contact.",
                    show_alert=True,
                )
                return
            updated_contact = await self._control_store.set_contact_status(
                contact_key, "active"
            )
            logger.info(
                "Button ctrl:pr (%s, %s, %s) -> active",
                contact_key.workspace_id,
                contact_key.platform,
                contact_key.contact_id,
            )
            overview = await self._control_store.get_overview(workspace_id)
            text, kb = render_paused_view(overview, self._callback_refs)
            plat_label = format_platform_label(contact_key.platform)
            decision = resolve_effective_status(
                global_paused=overview.global_paused,
                platform_paused=overview.platform_paused,
                platform=contact_key.platform,
                contact=updated_contact,
            )
            toast = f"{updated_contact.display_name} ({plat_label}) resumed."
            if decision.reason == "global_paused":
                toast += " (Global pause still ON)"
            elif decision.reason == "platform_paused":
                toast += f" ({plat_label} still paused)"
            await self._render_control_update(callback, text, kb, toast)
            return

        await self._safe_answer_callback(
            callback, "Invalid control action.", show_alert=True
        )

    async def register_bot_commands(self) -> None:
        """Register Telegram command autocomplete hints via ``set_my_commands``."""
        bot = self._get_or_create_bot()
        commands = [
            BotCommand(command="status", description="Show auto-reply status overview"),
            BotCommand(command="platforms", description="Pause/resume by platform"),
            BotCommand(command="contacts", description="Manage contacts by platform"),
            BotCommand(command="paused", description="List all paused contacts"),
            BotCommand(command="pause_all", description="Pause all auto-replies"),
            BotCommand(command="resume_all", description="Resume global auto-replies"),
            BotCommand(
                command="pause", description="Pause one platform (/pause <name>)"
            ),
            BotCommand(
                command="resume", description="Resume one platform (/resume <name>)"
            ),
            BotCommand(
                command="summarize",
                description="Summarize unread group chats (/summarize [hours])",
            ),
            BotCommand(command="cancel", description="Cancel reply edit mode"),
        ]
        try:
            await bot.set_my_commands(commands)
        except TelegramAPIError as exc:
            logger.warning("Could not register bot commands: %s", exc)

    def resolve_allowed_updates(self) -> list[str]:
        """Derive ``allowed_updates`` strictly from registered router handlers."""
        return list(self._dispatcher.resolve_used_update_types())

    def create_escalation_webhook_handler(
        self,
        *,
        secret_token: str | None = None,
        dedup_store: TelegramUpdateDedupStore | None = None,
        delete_webhook_on_shutdown: bool | None = None,
    ) -> TelegramWebhookHandler:
        """Build a :class:`TelegramWebhookHandler` reusing this bot's dispatcher."""
        bot = self._get_or_create_bot()
        resolved_secret = (
            secret_token if secret_token is not None else settings.webhook_secret
        )
        resolved_delete = (
            delete_webhook_on_shutdown
            if delete_webhook_on_shutdown is not None
            else settings.delete_webhook_on_shutdown
        )
        return TelegramWebhookHandler(
            bot_name="escalation",
            bot=bot,
            dispatcher=self._dispatcher,
            secret_token=resolved_secret or "",
            allowed_updates=self.resolve_allowed_updates(),
            dedup_store=dedup_store,
            delete_webhook_on_shutdown=resolved_delete,
        )

    async def register_escalation_webhook(
        self,
        *,
        url: str | None = None,
        secret_token: str | None = None,
        max_connections: int | None = None,
        drop_pending_updates: bool | None = None,
        register_commands: bool = False,
    ) -> dict[str, object]:
        """Register the Escalation Bot webhook using ``resolve_allowed_updates()``."""
        bot = self._get_or_create_bot()
        result = await register_webhook(
            bot,
            url if url is not None else (settings.webhook_url or ""),
            secret_token
            if secret_token is not None
            else (settings.webhook_secret or ""),
            self.resolve_allowed_updates(),
            max_connections=(
                max_connections
                if max_connections is not None
                else settings.webhook_max_connections
            ),
            drop_pending_updates=(
                drop_pending_updates
                if drop_pending_updates is not None
                else settings.drop_pending_updates
            ),
        )
        if register_commands:
            await self.register_bot_commands()
        return result

    async def remove_escalation_webhook(
        self,
        *,
        drop_pending_updates: bool = False,
    ) -> bool:
        """Delete the Escalation Bot webhook (e.g., before local polling)."""
        bot = self._get_or_create_bot()
        return await remove_webhook(bot, drop_pending_updates=drop_pending_updates)

    async def start_polling(self, *, delete_webhook_first: bool = False) -> None:
        """Register bot commands and start long-polling (local-dev/CLI only).

        Production defaults to webhook transport via
        :meth:`create_escalation_webhook_handler`. Pass
        ``delete_webhook_first=True`` only when explicitly switching a bot
        back from webhook mode to local polling.
        """
        bot = self._get_or_create_bot()
        if delete_webhook_first:
            await remove_webhook(bot, drop_pending_updates=False)
        await self.register_bot_commands()
        await self._dispatcher.start_polling(bot)

    async def stop(self) -> None:
        """Stop polling (if running) and cleanly close the underlying HTTP session."""
        try:
            await self._dispatcher.stop_polling()
        except RuntimeError:
            # Raised by aiogram when polling was not started on this dispatcher.
            pass
        if self._bot is not None:
            session = getattr(self._bot, "session", None)
            if session is not None and not getattr(session, "closed", False):
                await session.close()
