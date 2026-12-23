"""Comprehensive unit tests for the bidirectional Telegram Escalation Bot."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import Message
from pydantic import ValidationError

from telegram_bot import (
    MAX_CALLBACK_DATA_BYTES,
    MAX_MESSAGE_LENGTH,
    AccountLinkRequest,
    AutoReplyDecision,
    EditReplyStates,
    EscalationActionResult,
    EscalationAlert,
    InvalidLinkTokenError,
    TelegramBotConfig,
    TelegramBotConfigError,
    TelegramDeliveryError,
    TelegramEscalationBot,
    build_auto_reply_callback_data,
    build_callback_data,
    build_escalation_keyboard,
    format_escalation_alert,
    parse_auto_reply_callback_data,
    parse_callback_data,
)

FULL_UUID = "123e4567-e89b-12d3-a456-426614174000"


def _make_alert(
    *,
    escalation_id: str = FULL_UUID,
    chat_id: int = 999001,
    contact_name: str = "Karim <VIP>",
    incoming_messages: list[str] | None = None,
    reason: str = "Financial inquiry detected",
    confidence: float = 0.42,
    suggested_draft: str | None = "Salam khoya, nchofek ghedwa nchlh!",
) -> EscalationAlert:
    return EscalationAlert(
        escalation_id=escalation_id,
        workspace_id="ws-1",
        telegram_chat_id=chat_id,
        platform="telegram",
        contact_name=contact_name,
        contact_id="contact-42",
        incoming_messages=incoming_messages
        or ["Salam, bghit nse9sik 3la CCP & l'prix? _urgent_ *now* `code`"],
        reason=reason,
        confidence=confidence,
        suggested_draft=suggested_draft,
    )


def _make_fsm_context(
    storage: MemoryStorage, chat_id: int = 999001, user_id: int = 999001
) -> FSMContext:
    key = StorageKey(bot_id=123, chat_id=chat_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def _make_fake_bot(sent_ids: list[int] | None = None) -> MagicMock:
    counter = {"n": 100}
    ids = sent_ids if sent_ids is not None else []

    async def _send_message(**_kwargs):
        counter["n"] += 1
        ids.append(counter["n"])
        return SimpleNamespace(message_id=counter["n"])

    fake = MagicMock()
    fake.send_message = AsyncMock(side_effect=_send_message)
    fake.edit_message_text = AsyncMock()
    fake.session = SimpleNamespace(closed=False, close=AsyncMock())
    return fake


def _make_callback(
    *,
    data: str,
    chat_id: int = 999001,
    message_id: int = 101,
    html_text: str = "<b>Alert</b>",
) -> SimpleNamespace:
    msg = MagicMock(spec=Message)
    msg.chat = SimpleNamespace(id=chat_id)
    msg.message_id = message_id
    msg.html_text = html_text
    msg.text = "Alert"
    msg.answer = AsyncMock()
    msg.edit_text = AsyncMock()
    return SimpleNamespace(
        data=data,
        message=msg,
        from_user=SimpleNamespace(id=chat_id),
        answer=AsyncMock(),
    )


def test_callback_data_short_prefixes_and_64_byte_limit():
    for action in ("approve", "edit", "take_over"):
        data = build_callback_data(action, FULL_UUID)
        assert len(data.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES
        assert parse_callback_data(data) == (action, FULL_UUID)

    assert build_callback_data("approve", FULL_UUID) == f"esc:ok:{FULL_UUID}"
    assert build_callback_data("edit", FULL_UUID) == f"esc:ed:{FULL_UUID}"
    assert build_callback_data("take_over", FULL_UUID) == f"esc:to:{FULL_UUID}"

    ar_on = build_auto_reply_callback_data(True, FULL_UUID)
    ar_off = build_auto_reply_callback_data(False, FULL_UUID)
    assert len(ar_on.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES
    assert len(ar_off.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES
    assert ar_on == f"ar:on:{FULL_UUID}"
    assert ar_off == f"ar:off:{FULL_UUID}"
    assert parse_auto_reply_callback_data(ar_on) == (True, FULL_UUID)
    assert parse_auto_reply_callback_data(ar_off) == (False, FULL_UUID)

    assert parse_callback_data("invalid:data") is None
    assert parse_callback_data("esc:unknown:123") is None
    assert parse_auto_reply_callback_data("ar:maybe:123") is None

    with pytest.raises(ValueError):
        build_callback_data("take_over", "x" * 58)
    with pytest.raises(ValueError):
        build_callback_data("edit", "bad:id")
    with pytest.raises(ValidationError):
        _make_alert(escalation_id="bad:id")
    with pytest.raises(ValidationError):
        _make_alert(escalation_id="é" * 30)  # 60 UTF-8 bytes > 57


def test_format_alert_escapes_html_and_enforces_4096_limit():
    alert_with_draft = _make_alert(suggested_draft="Bsahtek! <ok> & 'fine'")
    rendered = format_escalation_alert(alert_with_draft)
    assert "Telegram" in rendered
    assert "Karim &lt;VIP&gt;" in rendered
    assert "CCP &amp; l&#x27;prix?" in rendered
    assert "42%" in rendered
    assert "Bsahtek! &lt;ok&gt; &amp; &#x27;fine&#x27;" in rendered

    kb_with = build_escalation_keyboard(alert_with_draft)
    labels_with = [btn.text for row in kb_with.inline_keyboard for btn in row]
    assert labels_with == ["✅ Approve", "✏️ Edit Reply", "🛑 Take Over"]

    alert_no_draft = _make_alert(suggested_draft=None)
    assert "Suggested draft" not in format_escalation_alert(alert_no_draft)
    kb_without = build_escalation_keyboard(alert_no_draft)
    labels_without = [btn.text for row in kb_without.inline_keyboard for btn in row]
    assert labels_without == ["✏️ Edit Reply", "🛑 Take Over"]

    # Extreme payload with emojis & HTML special chars must stay strictly <= 4096 UTF-16 units.
    huge_alert = _make_alert(
        incoming_messages=["<script>alert('🔥&*')</script> " * 200] * 10,
        reason="Reason " * 200,
        suggested_draft="Draft <b>&</b> 😀 " * 300,
    )
    huge_rendered = format_escalation_alert(huge_alert)
    assert len(huge_rendered.encode("utf-16-le")) // 2 <= MAX_MESSAGE_LENGTH
    assert "<script>" not in huge_rendered


@pytest.mark.asyncio
async def test_config_errors_delivery_errors_and_stop(monkeypatch):
    monkeypatch.setattr("telegram_bot.bot.settings", TelegramBotConfig(bot_token=None))
    unconfigured = TelegramEscalationBot(bot_token="   ")
    with pytest.raises(TelegramBotConfigError):
        await unconfigured.send_escalation_alert(_make_alert())

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot)
    msg_id = await bot.send_escalation_alert(_make_alert())
    assert msg_id == 101

    # Benign "message is not modified" must be suppressed.
    fake_bot.edit_message_text = AsyncMock(
        side_effect=TelegramBadRequest(
            method=EditMessageText(chat_id=999001, message_id=101, text="same"),
            message="Bad Request: message is not modified",
        )
    )
    await bot._safe_edit_message(chat_id=999001, message_id=101, text="same")

    # Non-benign send failure raises TelegramDeliveryError.
    fake_bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(
            method=SendMessage(chat_id=999001, text="hi"),
            message="chat not found",
        )
    )
    with pytest.raises(TelegramDeliveryError):
        await bot.send_escalation_alert(_make_alert(escalation_id="esc-err"))

    await bot.stop()
    fake_bot.session.close.assert_awaited_once()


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
    assert linked_requests == [
        AccountLinkRequest(
            token="valid-tok",
            telegram_chat_id=555,
            telegram_username="ayoub_dev",
        )
    ]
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
        chat=SimpleNamespace(id=555), from_user=None, answer=AsyncMock()
    )
    await bot._handle_start(
        bad_msg, CommandObject(prefix="/", command="start", args="bad-token")
    )
    assert "invalid or expired" in bad_msg.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_wrong_chat_id_rejected_for_buttons_and_edit_fsm():
    actions: list[EscalationActionResult] = []
    decisions: list[AutoReplyDecision] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    async def on_decision(decision: AutoReplyDecision) -> None:
        decisions.append(decision)

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_escalation_action=on_action,
        on_auto_reply_decision=on_decision,
    )
    alert = _make_alert(chat_id=999001)
    msg_id = await bot.send_escalation_alert(alert)

    storage = MemoryStorage()
    intruder_state = _make_fsm_context(storage, chat_id=888888, user_id=888888)
    intruder_cb = _make_callback(
        data=build_callback_data("approve", alert.escalation_id),
        chat_id=888888,
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(intruder_cb, intruder_state)
    assert actions == []
    assert intruder_cb.answer.await_args.kwargs["show_alert"] is True
    assert "not authorized" in intruder_cb.answer.await_args.args[0].lower()

    # Forged FSM edit from wrong chat_id is also blocked.
    await intruder_state.set_state(EditReplyStates.waiting_for_reply)
    await intruder_state.update_data(escalation_id=alert.escalation_id)
    intruder_reply = SimpleNamespace(
        chat=SimpleNamespace(id=888888),
        text="hacked reply",
        answer=AsyncMock(),
    )
    await bot._handle_edit_reply_text(intruder_reply, intruder_state)
    assert actions == []
    assert "not authorized" in intruder_reply.answer.await_args.args[0].lower()

    # Wrong chat_id on auto-reply follow-up button is also blocked.
    intruder_ar = _make_callback(
        data=build_auto_reply_callback_data(False, alert.escalation_id),
        chat_id=888888,
        message_id=999,
    )
    await bot._handle_auto_reply_callback(intruder_ar)
    assert decisions == []
    assert intruder_ar.answer.await_args.kwargs["show_alert"] is True


@pytest.mark.asyncio
async def test_edit_reply_strips_buttons_and_blocks_replay_and_approve():
    actions: list[EscalationActionResult] = []
    sent_ids: list[int] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    fake_bot = _make_fake_bot(sent_ids)
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_escalation_action=on_action,
    )
    alert = _make_alert(escalation_id=FULL_UUID, chat_id=999001)
    alert_msg_id = await bot.send_escalation_alert(alert)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    # 1. Tap Edit Reply.
    edit_cb = _make_callback(
        data=build_callback_data("edit", FULL_UUID),
        chat_id=999001,
        message_id=alert_msg_id,
    )
    await bot._handle_escalation_callback(edit_cb, state)
    assert await state.get_state() == EditReplyStates.waiting_for_reply.state
    edit_cb.answer.assert_awaited_once()

    # Non-text and whitespace replies keep user in edit mode without resolving.
    non_text_msg = SimpleNamespace(chat=SimpleNamespace(id=999001), answer=AsyncMock())
    await bot._handle_edit_reply_non_text(non_text_msg)
    assert "plain text" in non_text_msg.answer.await_args.args[0].lower()

    blank_msg = SimpleNamespace(
        chat=SimpleNamespace(id=999001), text="   ", answer=AsyncMock()
    )
    await bot._handle_edit_reply_text(blank_msg, state)
    assert await state.get_state() == EditReplyStates.waiting_for_reply.state
    assert actions == []

    # 2. Send valid custom reply -> resolves once, strips original buttons, sends AR prompt.
    reply_msg = SimpleNamespace(
        chat=SimpleNamespace(id=999001),
        text="Wlh doka nchouf w nred 3lik <ok>",
        answer=AsyncMock(),
    )
    await bot._handle_edit_reply_text(reply_msg, state)
    assert await state.get_state() is None
    assert len(actions) == 1
    assert actions[0] == EscalationActionResult(
        escalation_id=FULL_UUID,
        action="edit",
        custom_reply_text="Wlh doka nchouf w nred 3lik <ok>",
        acted_by_chat_id=999001,
    )
    # Original alert edited with reply_markup=None and escaped custom reply text.
    fake_bot.edit_message_text.assert_awaited_once()
    edit_kwargs = fake_bot.edit_message_text.await_args.kwargs
    assert edit_kwargs["chat_id"] == 999001
    assert edit_kwargs["message_id"] == alert_msg_id
    assert edit_kwargs["reply_markup"] is None
    assert "Custom reply sent" in edit_kwargs["text"]
    assert "&lt;ok&gt;" in edit_kwargs["text"]

    # Post-action Continue / Stop Auto-Reply follow-up message was sent (2nd send_message call).
    assert fake_bot.send_message.await_count == 2
    ar_kwargs = fake_bot.send_message.await_args_list[1].kwargs
    assert "keep auto-replying" in ar_kwargs["text"].lower()
    ar_labels = [
        btn.text for row in ar_kwargs["reply_markup"].inline_keyboard for btn in row
    ]
    assert ar_labels == ["▶️ Continue Auto-Reply", "⏸️ Stop Auto-Reply"]

    # 3. Repeated Edit Reply attempt is blocked.
    edit_cb_again = _make_callback(
        data=build_callback_data("edit", FULL_UUID),
        chat_id=999001,
        message_id=alert_msg_id,
    )
    await bot._handle_escalation_callback(edit_cb_again, state)
    assert len(actions) == 1
    assert edit_cb_again.answer.await_args.kwargs["show_alert"] is True
    assert "already been handled" in edit_cb_again.answer.await_args.args[0].lower()

    # 4. Clicking Approve after Edit Reply is also blocked.
    approve_after = _make_callback(
        data=build_callback_data("approve", FULL_UUID),
        chat_id=999001,
        message_id=alert_msg_id,
    )
    await bot._handle_escalation_callback(approve_after, state)
    assert len(actions) == 1
    assert approve_after.answer.await_args.kwargs["show_alert"] is True
    assert "already been handled" in approve_after.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_rapid_double_tap_approve_fires_callback_only_once():
    call_count = 0

    async def slow_action(_result: EscalationActionResult) -> None:
        nonlocal call_count
        await asyncio.sleep(0.05)
        call_count += 1

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_escalation_action=slow_action,
    )
    alert = _make_alert(escalation_id="esc-race")
    msg_id = await bot.send_escalation_alert(alert)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    cb1 = _make_callback(
        data=build_callback_data("approve", "esc-race"),
        message_id=msg_id,
    )
    cb2 = _make_callback(
        data=build_callback_data("approve", "esc-race"),
        message_id=msg_id,
    )
    await asyncio.gather(
        bot._handle_escalation_callback(cb1, state),
        bot._handle_escalation_callback(cb2, state),
    )

    assert call_count == 1
    toast_texts = [
        cb1.answer.await_args.args[0],
        cb2.answer.await_args.args[0],
    ]
    assert any("approved" in t.lower() for t in toast_texts)
    assert any("already been handled" in t.lower() for t in toast_texts)
    # Exactly one auto-reply continuation prompt should be sent.
    assert fake_bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_take_over_during_edit_cancels_fsm_and_skips_auto_reply_prompt():
    actions: list[EscalationActionResult] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_escalation_action=on_action,
    )
    alert = _make_alert(escalation_id="esc-takeover")
    msg_id = await bot.send_escalation_alert(alert)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    # Enter editing mode first.
    edit_cb = _make_callback(
        data=build_callback_data("edit", "esc-takeover"),
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(edit_cb, state)
    assert await state.get_state() == EditReplyStates.waiting_for_reply.state

    # Now tap Take Over directly without /cancel.
    take_cb = _make_callback(
        data=build_callback_data("take_over", "esc-takeover"),
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(take_cb, state)
    assert await state.get_state() is None
    assert len(actions) == 1
    assert actions[0].action == "take_over"
    # No auto-reply continuation prompt for Take Over!
    assert fake_bot.send_message.await_count == 1
    edit_kwargs = fake_bot.edit_message_text.await_args.kwargs
    assert edit_kwargs["reply_markup"] is None
    assert "paused for" in edit_kwargs["text"].lower()
    assert "kifi dashboard" in edit_kwargs["text"].lower()


@pytest.mark.asyncio
async def test_cancel_restores_pending_so_other_action_works():
    actions: list[EscalationActionResult] = []

    async def on_action(result: EscalationActionResult) -> None:
        actions.append(result)

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_escalation_action=on_action,
    )
    alert = _make_alert(escalation_id="esc-cancel")
    msg_id = await bot.send_escalation_alert(alert)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    edit_cb = _make_callback(
        data=build_callback_data("edit", "esc-cancel"),
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(edit_cb, state)
    rec = await bot.state_store.get("esc-cancel")
    assert rec is not None and rec.status == "editing"

    cancel_msg = SimpleNamespace(chat=SimpleNamespace(id=999001), answer=AsyncMock())
    await bot._handle_cancel(cancel_msg, state)
    assert await state.get_state() is None
    rec = await bot.state_store.get("esc-cancel")
    assert rec is not None and rec.status == "pending"

    # Original alert buttons were NOT stripped, and Approve still succeeds afterward.
    approve_cb = _make_callback(
        data=build_callback_data("approve", "esc-cancel"),
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(approve_cb, state)
    assert len(actions) == 1
    assert actions[0].action == "approve"


@pytest.mark.asyncio
async def test_auto_reply_follow_up_is_strictly_one_time():
    decisions: list[AutoReplyDecision] = []

    async def on_decision(decision: AutoReplyDecision) -> None:
        decisions.append(decision)

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(
        bot_token="123:test",
        bot=fake_bot,
        on_auto_reply_decision=on_decision,
    )
    alert = _make_alert(escalation_id="esc-ar", contact_name="Amine")
    msg_id = await bot.send_escalation_alert(alert)
    storage = MemoryStorage()
    state = _make_fsm_context(storage)

    # Approve sends follow-up message #102.
    approve_cb = _make_callback(
        data=build_callback_data("approve", "esc-ar"),
        message_id=msg_id,
    )
    await bot._handle_escalation_callback(approve_cb, state)
    assert fake_bot.send_message.await_count == 2

    # First tap: Stop Auto-Reply.
    stop_cb = _make_callback(
        data=build_auto_reply_callback_data(False, "esc-ar"),
        message_id=102,
    )
    await bot._handle_auto_reply_callback(stop_cb)
    assert decisions == [
        AutoReplyDecision(
            escalation_id="esc-ar",
            workspace_id="ws-1",
            platform="telegram",
            contact_id="contact-42",
            keep_auto_reply=False,
            acted_by_chat_id=999001,
        )
    ]
    ar_edit = fake_bot.edit_message_text.await_args.kwargs
    assert ar_edit["message_id"] == 102
    assert ar_edit["reply_markup"] is None
    assert "paused for" in ar_edit["text"].lower()
    assert "kifi dashboard" in ar_edit["text"].lower()

    # Second tap (Continue Auto-Reply) must be rejected cleanly.
    continue_cb = _make_callback(
        data=build_auto_reply_callback_data(True, "esc-ar"),
        message_id=102,
    )
    await bot._handle_auto_reply_callback(continue_cb)
    assert len(decisions) == 1
    assert continue_cb.answer.await_args.kwargs["show_alert"] is True
    assert "already been recorded" in continue_cb.answer.await_args.args[0].lower()
