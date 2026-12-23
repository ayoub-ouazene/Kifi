"""Unit tests for the standalone bidirectional Telegram Escalation Bot."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import SendMessage
from aiogram.types import Message

from telegram_bot import (
    AccountLinkRequest,
    EditReplyStates,
    EscalationActionResult,
    EscalationAlert,
    InvalidLinkTokenError,
    TelegramBotConfig,
    TelegramBotConfigError,
    TelegramDeliveryError,
    TelegramEscalationBot,
    build_callback_data,
    build_escalation_keyboard,
    format_escalation_alert,
    parse_callback_data,
)


def _make_alert(
    *, suggested_draft: str | None = "Salam khoya, nchofek ghedwa nchlh!"
) -> EscalationAlert:
    return EscalationAlert(
        escalation_id="esc-1234-abcd",
        workspace_id="ws-1",
        telegram_chat_id=999001,
        platform="telegram",
        contact_name="Karim <VIP>",
        contact_id="contact-42",
        incoming_messages=["Salam, bghit nse9sik 3la CCP & l'prix?"],
        reason="Financial inquiry detected",
        confidence=0.42,
        suggested_draft=suggested_draft,
    )


def _make_fsm_context(
    storage: MemoryStorage, chat_id: int = 999001, user_id: int = 999001
) -> FSMContext:
    key = StorageKey(bot_id=123, chat_id=chat_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def test_callback_data_roundtrip_and_limit():
    data = build_callback_data("take_over", "123e4567-e89b-12d3-a456-426614174000")
    assert len(data.encode("utf-8")) <= 64
    assert parse_callback_data(data) == (
        "take_over",
        "123e4567-e89b-12d3-a456-426614174000",
    )
    assert parse_callback_data("invalid:data") is None
    assert parse_callback_data("esc:unknown:123") is None
    with pytest.raises(ValueError):
        build_callback_data("take_over", "x" * 60)


def test_format_alert_escapes_html_and_keyboard_respects_draft():
    alert_with_draft = _make_alert(suggested_draft="Bsahtek! <ok>")
    rendered = format_escalation_alert(alert_with_draft)
    assert "Telegram" in rendered
    assert "Karim &lt;VIP&gt;" in rendered
    assert "CCP &amp; l&#x27;prix?" in rendered
    assert "42%" in rendered
    assert "Financial inquiry detected" in rendered
    assert "Bsahtek! &lt;ok&gt;" in rendered

    kb_with = build_escalation_keyboard(alert_with_draft)
    labels_with = [btn.text for row in kb_with.inline_keyboard for btn in row]
    assert labels_with == ["✅ Approve", "✏️ Edit Reply", "🛑 Take Over"]

    alert_no_draft = _make_alert(suggested_draft=None)
    assert "Suggested draft" not in format_escalation_alert(alert_no_draft)
    kb_without = build_escalation_keyboard(alert_no_draft)
    labels_without = [btn.text for row in kb_without.inline_keyboard for btn in row]
    assert labels_without == ["✏️ Edit Reply", "🛑 Take Over"]


@pytest.mark.asyncio
async def test_send_escalation_alert_and_missing_token_error(monkeypatch):
    monkeypatch.setattr("telegram_bot.bot.settings", TelegramBotConfig(bot_token=None))
    unconfigured = TelegramEscalationBot(bot_token="")
    with pytest.raises(TelegramBotConfigError):
        await unconfigured.send_escalation_alert(_make_alert())

    fake_bot = MagicMock()
    fake_bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=777))
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot)
    msg_id = await bot.send_escalation_alert(_make_alert())
    assert msg_id == 777
    fake_bot.send_message.assert_awaited_once()
    kwargs = fake_bot.send_message.await_args.kwargs
    assert kwargs["chat_id"] == 999001
    assert kwargs["reply_markup"] is not None

    fake_bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(
            method=SendMessage(chat_id=999001, text="hi"),
            message="chat not found",
        )
    )
    with pytest.raises(TelegramDeliveryError):
        await bot.send_escalation_alert(_make_alert())


@pytest.mark.asyncio
async def test_start_token_account_linking_success_and_invalid():
    linked_requests: list[AccountLinkRequest] = []

    async def on_link(req: AccountLinkRequest) -> bool:
        if req.token == "expired-token":
            raise InvalidLinkTokenError("Token expired")
        if req.token == "bad-token":
            return False
        linked_requests.append(req)
        return True

    bot = TelegramEscalationBot(bot_token="123:test", on_link_account=on_link)

    ok_msg = SimpleNamespace(
        chat=SimpleNamespace(id=555),
        from_user=SimpleNamespace(username="ayoub_dev"),
        answer=AsyncMock(),
    )
    await bot._handle_start(
        ok_msg, CommandObject(prefix="/", command="start", args="valid-tok")
    )
    assert len(linked_requests) == 1
    assert linked_requests[0] == AccountLinkRequest(
        token="valid-tok",
        telegram_chat_id=555,
        telegram_username="ayoub_dev",
    )
    assert "linked to Kifi" in ok_msg.answer.await_args.args[0]

    expired_msg = SimpleNamespace(
        chat=SimpleNamespace(id=555),
        from_user=SimpleNamespace(username="ayoub_dev"),
        answer=AsyncMock(),
    )
    await bot._handle_start(
        expired_msg, CommandObject(prefix="/", command="start", args="expired-token")
    )
    assert "Token expired" in expired_msg.answer.await_args.args[0]

    bad_msg = SimpleNamespace(
        chat=SimpleNamespace(id=555),
        from_user=None,
        answer=AsyncMock(),
    )
    await bot._handle_start(
        bad_msg, CommandObject(prefix="/", command="start", args="bad-token")
    )
    assert "invalid or expired" in bad_msg.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_approve_and_take_over_callbacks():
    actions: list[EscalationActionResult] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    bot = TelegramEscalationBot(bot_token="123:test", on_escalation_action=on_action)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    # Approve callback
    approve_msg = MagicMock(spec=Message)
    approve_msg.chat = SimpleNamespace(id=999001)
    approve_msg.html_text = "<b>Alert</b>"
    approve_msg.text = "Alert"
    approve_msg.edit_text = AsyncMock()
    approve_cb = SimpleNamespace(
        data=build_callback_data("approve", "esc-1"),
        message=approve_msg,
        from_user=SimpleNamespace(id=999001),
        answer=AsyncMock(),
    )
    await bot._handle_escalation_callback(approve_cb, state)
    assert actions[-1] == EscalationActionResult(
        escalation_id="esc-1",
        action="approve",
        custom_reply_text=None,
        acted_by_chat_id=999001,
    )
    approve_msg.edit_text.assert_awaited_once()
    assert approve_msg.edit_text.await_args.kwargs["reply_markup"] is None
    assert "Approved and sent" in approve_msg.edit_text.await_args.args[0]

    # Take Over callback
    take_msg = MagicMock(spec=Message)
    take_msg.chat = SimpleNamespace(id=999001)
    take_msg.html_text = "<b>Alert</b>"
    take_msg.text = "Alert"
    take_msg.edit_text = AsyncMock()
    take_cb = SimpleNamespace(
        data=build_callback_data("take_over", "esc-2"),
        message=take_msg,
        from_user=SimpleNamespace(id=999001),
        answer=AsyncMock(),
    )
    await bot._handle_escalation_callback(take_cb, state)
    assert actions[-1] == EscalationActionResult(
        escalation_id="esc-2",
        action="take_over",
        custom_reply_text=None,
        acted_by_chat_id=999001,
    )
    take_msg.edit_text.assert_awaited_once()
    assert take_msg.edit_text.await_args.kwargs["reply_markup"] is None
    assert "Auto-reply is paused" in take_msg.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_edit_reply_fsm_flow_and_cancel():
    actions: list[EscalationActionResult] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    bot = TelegramEscalationBot(bot_token="123:test", on_escalation_action=on_action)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    edit_msg = MagicMock(spec=Message)
    edit_msg.chat = SimpleNamespace(id=999001)
    edit_msg.answer = AsyncMock()
    edit_cb = SimpleNamespace(
        data=build_callback_data("edit", "esc-edit-99"),
        message=edit_msg,
        from_user=SimpleNamespace(id=999001),
        answer=AsyncMock(),
    )
    await bot._handle_escalation_callback(edit_cb, state)
    assert await state.get_state() == EditReplyStates.waiting_for_reply.state
    edit_msg.answer.assert_awaited_once()

    reply_msg = SimpleNamespace(
        chat=SimpleNamespace(id=999001),
        text="Wlh doka nchouf w nred 3lik",
        answer=AsyncMock(),
    )
    await bot._handle_edit_reply_text(reply_msg, state)
    assert await state.get_state() is None
    assert actions == [
        EscalationActionResult(
            escalation_id="esc-edit-99",
            action="edit",
            custom_reply_text="Wlh doka nchouf w nred 3lik",
            acted_by_chat_id=999001,
        )
    ]
    assert "sent" in reply_msg.answer.await_args.args[0].lower()

    # Verify /cancel exits edit mode without triggering callback
    await bot._handle_escalation_callback(edit_cb, state)
    assert await state.get_state() == EditReplyStates.waiting_for_reply.state
    cancel_msg = SimpleNamespace(chat=SimpleNamespace(id=999001), answer=AsyncMock())
    await bot._handle_cancel(cancel_msg, state)
    assert await state.get_state() is None
    assert len(actions) == 1
    assert "cancelled" in cancel_msg.answer.await_args.args[0].lower()
