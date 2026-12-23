"""Unit tests for platform-scoped auto-reply controls in telegram_bot."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.filters import CommandObject
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from telegram_bot import (
    CONTACTS_PAGE_SIZE,
    MAX_CALLBACK_DATA_BYTES,
    ContactKey,
    ContactRecord,
    ControlCallbackRefs,
    EditReplyStates,
    EscalationAlert,
    InMemoryAutoReplyControlStore,
    TelegramEscalationBot,
    build_auto_reply_callback_data,
    build_callback_data,
    build_demo_auto_reply_store,
    render_contacts_list_view,
    render_contacts_platform_picker_view,
    render_paused_view,
    render_platform_detail_view,
    render_platforms_view,
    render_status_view,
    resolve_effective_status,
)


def _make_fake_bot() -> MagicMock:
    counter = {"n": 200}

    async def _send_message(**_kwargs):
        counter["n"] += 1
        return SimpleNamespace(message_id=counter["n"])

    fake = MagicMock()
    fake.id = 12345
    fake.send_message = AsyncMock(side_effect=_send_message)
    fake.edit_message_text = AsyncMock()
    fake.set_my_commands = AsyncMock()
    fake.session = SimpleNamespace(closed=False, close=AsyncMock())
    return fake


def _make_msg(chat_id: int = 111) -> SimpleNamespace:
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id),
        from_user=SimpleNamespace(id=chat_id, username="owner"),
        answer=AsyncMock(),
    )


def _make_callback(
    data: str, *, chat_id: int = 111, message_id: int = 50
) -> SimpleNamespace:
    msg = MagicMock(spec=Message)
    msg.chat = SimpleNamespace(id=chat_id)
    msg.message_id = message_id
    msg.html_text = "<b>Menu</b>"
    msg.text = "Menu"
    msg.answer = AsyncMock()
    msg.edit_text = AsyncMock()
    return SimpleNamespace(
        data=data,
        message=msg,
        from_user=SimpleNamespace(id=chat_id),
        answer=AsyncMock(),
    )


def _assert_all_buttons_fit(markup) -> None:
    for row in markup.inline_keyboard:
        for btn in row:
            assert btn.callback_data is not None
            assert len(btn.callback_data.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES


def test_three_level_precedence_and_paused_until_expiry():
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    active_contact = ContactRecord(
        workspace_id="ws-1",
        platform="instagram",
        contact_id="c1",
        display_name="Ahmed",
        status="active",
    )
    manual_contact = ContactRecord(
        workspace_id="ws-1",
        platform="instagram",
        contact_id="c2",
        display_name="Karim",
        status="paused_manual",
    )
    future_snooze = ContactRecord(
        workspace_id="ws-1",
        platform="instagram",
        contact_id="c3",
        display_name="Yasmine",
        status="paused_until",
        paused_until=now + timedelta(minutes=30),
    )
    expired_snooze = ContactRecord(
        workspace_id="ws-1",
        platform="instagram",
        contact_id="c4",
        display_name="Lina",
        status="paused_until",
        paused_until=now - timedelta(minutes=1),
    )

    # 1. Global pause overrides everything without changing saved_contact_status.
    dec = resolve_effective_status(
        global_paused=True,
        platform_paused={"instagram": False},
        platform="instagram",
        contact=active_contact,
        now=now,
    )
    assert not dec.allowed
    assert dec.reason == "global_paused"
    assert dec.saved_contact_status == "active"

    # 2. Platform pause overrides active contact only on that platform.
    dec_ig = resolve_effective_status(
        global_paused=False,
        platform_paused={"instagram": True, "telegram": False},
        platform="instagram",
        contact=active_contact,
        now=now,
    )
    assert not dec_ig.allowed and dec_ig.reason == "platform_paused"

    dec_tg = resolve_effective_status(
        global_paused=False,
        platform_paused={"instagram": True, "telegram": False},
        platform="telegram",
        contact=None,
        now=now,
    )
    assert dec_tg.allowed and dec_tg.reason == "active"

    # 3. Contact-level checks: manual, future paused_until, expired paused_until.
    dec_manual = resolve_effective_status(
        global_paused=False,
        platform_paused={},
        platform="instagram",
        contact=manual_contact,
        now=now,
    )
    assert not dec_manual.allowed and dec_manual.reason == "contact_paused_manual"

    dec_future = resolve_effective_status(
        global_paused=False,
        platform_paused={},
        platform="instagram",
        contact=future_snooze,
        now=now,
    )
    assert not dec_future.allowed and dec_future.reason == "contact_paused_until"

    dec_expired = resolve_effective_status(
        global_paused=False,
        platform_paused={},
        platform="instagram",
        contact=expired_snooze,
        now=now,
    )
    assert dec_expired.allowed and dec_expired.reason == "active"


@pytest.mark.asyncio
async def test_non_destructive_global_and_platform_resume():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-1")
    ahmed_ig = ContactKey(workspace_id="ws-1", platform="instagram", contact_id="ig_1")
    ahmed_tg = ContactKey(workspace_id="ws-1", platform="telegram", contact_id="tg_1")
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="instagram",
            contact_id="ig_1",
            display_name="Ahmed",
            status="paused_manual",
        )
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="telegram",
            contact_id="tg_1",
            display_name="Ahmed",
            status="active",
        )
    )

    await store.set_platform_paused("ws-1", "telegram", True)
    assert (await store.can_auto_reply(ahmed_tg)).reason == "platform_paused"
    assert (await store.can_auto_reply(ahmed_ig)).reason == "contact_paused_manual"

    await store.set_global_paused("ws-1", True)
    assert (await store.can_auto_reply(ahmed_tg)).reason == "global_paused"
    assert (await store.can_auto_reply(ahmed_ig)).reason == "global_paused"

    # Resuming global must preserve Telegram platform pause AND Ahmed IG manual pause.
    await store.set_global_paused("ws-1", False)
    assert (await store.can_auto_reply(ahmed_tg)).reason == "platform_paused"
    assert (await store.can_auto_reply(ahmed_ig)).reason == "contact_paused_manual"

    # Resuming Telegram leaves Ahmed IG paused and restores Ahmed TG to allowed.
    await store.set_platform_paused("ws-1", "telegram", False)
    assert (await store.can_auto_reply(ahmed_tg)).allowed is True
    assert (await store.can_auto_reply(ahmed_ig)).reason == "contact_paused_manual"


@pytest.mark.asyncio
async def test_unlinked_chat_blocked_from_all_commands_and_callbacks():
    store = build_demo_auto_reply_store("ws-1")
    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)

    unlinked = _make_msg(chat_id=999999)
    await bot._handle_status(unlinked)
    await bot._handle_pause_all(unlinked)
    await bot._handle_resume_all(unlinked)
    await bot._handle_platforms(unlinked)
    await bot._handle_pause_platform(
        unlinked, CommandObject(prefix="/", command="pause", args="instagram")
    )
    await bot._handle_resume_platform(
        unlinked, CommandObject(prefix="/", command="resume", args="instagram")
    )
    await bot._handle_contacts(
        unlinked, CommandObject(prefix="/", command="contacts", args=None)
    )
    await bot._handle_paused(unlinked)

    assert unlinked.answer.await_count == 8
    for call in unlinked.answer.await_args_list:
        assert "not linked" in call.args[0].lower()

    cb = _make_callback("ctrl:st", chat_id=999999)
    await bot._handle_control_callback(cb)
    assert cb.answer.await_args.kwargs["show_alert"] is True
    assert "link your telegram" in cb.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_same_name_ahmed_cross_platform_isolation_via_buttons():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-1")
    ig_key = ContactKey(
        workspace_id="ws-1",
        platform="instagram",
        contact_id="ig_psid_012345678901234567890123456789012345",
    )
    tg_key = ContactKey(
        workspace_id="ws-1",
        platform="telegram",
        contact_id="tg_987654",
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="instagram",
            contact_id=ig_key.contact_id,
            display_name="Ahmed",
            status="active",
        )
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="telegram",
            contact_id=tg_key.contact_id,
            display_name="Ahmed",
            status="active",
        )
    )

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)

    ig_ref = bot.callback_refs.get_contact_ref(ig_key)
    toggle_cb = _make_callback(f"ctrl:ct:{ig_ref}:0", chat_id=111, message_id=77)
    await bot._handle_control_callback(toggle_cb)

    # Ahmed on Instagram paused; Ahmed on Telegram untouched!
    assert (await store.can_auto_reply(ig_key)).reason == "contact_paused_manual"
    assert (await store.can_auto_reply(tg_key)).allowed is True
    assert "instagram" in toggle_cb.answer.await_args.args[0].lower()
    assert "paused" in toggle_cb.answer.await_args.args[0].lower()

    # Toggling Ahmed on Instagram back while Instagram platform is paused warns in toast.
    await store.set_platform_paused("ws-1", "instagram", True)
    toggle_back_cb = _make_callback(f"ctrl:ct:{ig_ref}:0", chat_id=111, message_id=77)
    await bot._handle_control_callback(toggle_back_cb)
    ig_overview = await store.get_overview("ws-1")
    ig_rec = next(c for c in ig_overview.contacts if c.platform == "instagram")
    assert ig_rec.status == "active"
    assert "paused" in toggle_back_cb.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_pause_and_resume_platform_commands_and_unknown_platform():
    store = build_demo_auto_reply_store("ws-1")
    store.link_chat(111, "ws-1")
    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)

    msg = _make_msg(111)
    await bot._handle_pause_platform(
        msg, CommandObject(prefix="/", command="pause", args="InStAgRaM")
    )
    overview = await store.get_overview("ws-1")
    assert overview.platform_paused["instagram"] is True
    assert overview.platform_paused["telegram"] is False
    assert "instagram paused" in msg.answer.await_args.args[0].lower()

    await bot._handle_resume_platform(
        msg, CommandObject(prefix="/", command="resume", args="instagram")
    )
    overview = await store.get_overview("ws-1")
    assert overview.platform_paused["instagram"] is False
    assert "instagram resumed" in msg.answer.await_args.args[0].lower()

    # Unknown platform lists valid options.
    await bot._handle_pause_platform(
        msg, CommandObject(prefix="/", command="pause", args="tiktok")
    )
    err_text = msg.answer.await_args.args[0].lower()
    assert "unknown platform" in err_text
    assert "instagram" in err_text
    assert "telegram" in err_text


@pytest.mark.asyncio
async def test_contacts_pagination_and_callback_length_and_html_escaping():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-1")
    for idx in range(10):
        store.seed_contact(
            ContactRecord(
                workspace_id="ws-1",
                platform="instagram",
                contact_id=f"ig_meta_psid_long_value_{idx:020d}_uuid",
                display_name=f"User <{idx}> & 🔥",
                handle=f"@user_{idx}",
                status="paused_manual" if idx == 0 else "active",
            )
        )

    overview = await store.get_overview("ws-1")
    refs = ControlCallbackRefs()

    for view_text, kb in [
        render_status_view(overview, refs),
        render_platforms_view(overview, refs),
        render_platform_detail_view(overview, "instagram", refs),
        render_contacts_platform_picker_view(overview, refs),
        render_contacts_list_view(overview, "instagram", 0, refs),
        render_contacts_list_view(overview, "instagram", 1, refs),
        render_paused_view(overview, refs),
    ]:
        _assert_all_buttons_fit(kb)
        assert "<script>" not in view_text
        assert len(view_text.encode("utf-16-le")) // 2 <= 4096

    # Check HTML escaping in /paused.
    paused_text, _ = render_paused_view(overview, refs)
    assert "&lt;0&gt;" in paused_text
    assert "&amp;" in paused_text

    # Page 1 has CONTACTS_PAGE_SIZE contact buttons + nav row + toggle + back.
    p0_text, p0_kb = render_contacts_list_view(overview, "instagram", 0, refs)
    assert "Page 1/2" in p0_text
    contact_btns_p0 = [
        btn
        for row in p0_kb.inline_keyboard
        for btn in row
        if btn.callback_data and btn.callback_data.startswith("ctrl:ct:")
    ]
    assert len(contact_btns_p0) == CONTACTS_PAGE_SIZE
    assert any(btn.text == "Next ➡️" for row in p0_kb.inline_keyboard for btn in row)

    p1_text, p1_kb = render_contacts_list_view(overview, "instagram", 1, refs)
    assert "Page 2/2" in p1_text
    contact_btns_p1 = [
        btn
        for row in p1_kb.inline_keyboard
        for btn in row
        if btn.callback_data and btn.callback_data.startswith("ctrl:ct:")
    ]
    assert len(contact_btns_p1) == 10 - CONTACTS_PAGE_SIZE
    assert any(btn.text == "⬅️ Prev" for row in p1_kb.inline_keyboard for btn in row)


@pytest.mark.asyncio
async def test_cross_workspace_rejection_and_stale_ref_handling():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-A")
    store.link_chat(222, "ws-B")
    key_b = ContactKey(workspace_id="ws-B", platform="telegram", contact_id="tg_b1")
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-B",
            platform="telegram",
            contact_id="tg_b1",
            display_name="Bob",
            status="active",
        )
    )
    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)

    ref_b = bot.callback_refs.get_contact_ref(key_b)
    plat_ref_b = bot.callback_refs.get_platform_ref("ws-B", "telegram")

    # User A tries to toggle User B's contact and platform.
    cb_contact = _make_callback(f"ctrl:ct:{ref_b}:0", chat_id=111)
    await bot._handle_control_callback(cb_contact)
    assert cb_contact.answer.await_args.kwargs["show_alert"] is True
    assert "not authorized" in cb_contact.answer.await_args.args[0].lower()
    assert (await store.can_auto_reply(key_b)).allowed is True

    cb_plat = _make_callback(f"ctrl:pt:{plat_ref_b}:1", chat_id=111)
    await bot._handle_control_callback(cb_plat)
    assert cb_plat.answer.await_args.kwargs["show_alert"] is True
    assert (await store.get_overview("ws-B")).platform_paused["telegram"] is False

    # Stale / unknown ref shows friendly menu-expired alert.
    cb_stale = _make_callback("ctrl:ct:c_missing:0", chat_id=111)
    await bot._handle_control_callback(cb_stale)
    assert cb_stale.answer.await_args.kwargs["show_alert"] is True
    assert "expired" in cb_stale.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_take_over_and_stop_auto_reply_sync_with_control_store():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-1")
    tg_key = ContactKey(workspace_id="ws-1", platform="telegram", contact_id="tg_77")
    ig_key = ContactKey(workspace_id="ws-1", platform="instagram", contact_id="ig_77")
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="telegram",
            contact_id="tg_77",
            display_name="Tariq",
            status="active",
        )
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="instagram",
            contact_id="ig_77",
            display_name="Tariq",
            status="active",
        )
    )

    fake_bot = _make_fake_bot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)

    # 1. Take Over on Telegram pauses ONLY Tariq on Telegram.
    tg_alert = EscalationAlert(
        escalation_id="esc-tg-77",
        workspace_id="ws-1",
        telegram_chat_id=111,
        platform="telegram",
        contact_name="Tariq",
        contact_id="tg_77",
        incoming_messages=["CCP?"],
        reason="Financial query",
        confidence=0.35,
        suggested_draft="Ok",
    )
    msg_id = await bot.send_escalation_alert(tg_alert)
    storage = MemoryStorage()
    from aiogram.fsm.context import FSMContext

    state = FSMContext(
        storage=storage, key=StorageKey(bot_id=12345, chat_id=111, user_id=111)
    )
    take_cb = _make_callback(
        build_callback_data("take_over", "esc-tg-77"), chat_id=111, message_id=msg_id
    )
    await bot._handle_escalation_callback(take_cb, state)
    assert (await store.can_auto_reply(tg_key)).reason == "contact_paused_manual"
    assert (await store.can_auto_reply(ig_key)).allowed is True

    # 2. Approve + Stop Auto-Reply on Instagram pauses Tariq on Instagram.
    ig_alert = EscalationAlert(
        escalation_id="esc-ig-77",
        workspace_id="ws-1",
        telegram_chat_id=111,
        platform="instagram",
        contact_name="Tariq",
        contact_id="ig_77",
        incoming_messages=["Prix?"],
        reason="Low confidence",
        confidence=0.45,
        suggested_draft="Salam!",
    )
    ig_msg_id = await bot.send_escalation_alert(ig_alert)
    approve_cb = _make_callback(
        build_callback_data("approve", "esc-ig-77"), chat_id=111, message_id=ig_msg_id
    )
    await bot._handle_escalation_callback(approve_cb, state)
    stop_cb = _make_callback(
        build_auto_reply_callback_data(False, "esc-ig-77"),
        chat_id=111,
        message_id=203,
    )
    await bot._handle_auto_reply_callback(stop_cb)
    assert (await store.can_auto_reply(ig_key)).reason == "contact_paused_manual"


@pytest.mark.asyncio
async def test_edit_fsm_does_not_swallow_slash_control_commands():
    store = build_demo_auto_reply_store("ws-1")
    store.link_chat(111, "ws-1")
    sent_texts: list[str] = []

    async def fake_make_request(_bot, method, timeout=None):
        if isinstance(method, SendMessage):
            sent_texts.append(method.text)
            return Message(
                message_id=300,
                date=datetime.now(UTC),
                chat=Chat(id=111, type="private"),
                text=method.text,
            )
        if isinstance(method, (AnswerCallbackQuery, EditMessageText)):
            return True
        return True

    class _CallableFakeBot:
        id = 12345
        session = SimpleNamespace(
            closed=False,
            close=AsyncMock(),
            make_request=AsyncMock(side_effect=fake_make_request),
        )
        set_my_commands = AsyncMock()
        edit_message_text = AsyncMock()

        async def __call__(self, method, request_timeout=None):
            return await fake_make_request(self, method, timeout=request_timeout)

        async def send_message(self, chat_id, text, **kwargs):
            sent_texts.append(text)
            return SimpleNamespace(message_id=300)

    fake_bot = _CallableFakeBot()

    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)
    key = StorageKey(bot_id=12345, chat_id=111, user_id=111)
    await bot.dispatcher.storage.set_state(key, EditReplyStates.waiting_for_reply)
    await bot.dispatcher.storage.set_data(key, {"escalation_id": "esc-in-edit"})

    update = Update(
        update_id=1,
        message=Message(
            message_id=10,
            date=datetime.now(UTC),
            chat=Chat(id=111, type="private"),
            from_user=User(id=111, is_bot=False, first_name="Ayoub"),
            text="/status",
        ),
    )
    await bot.dispatcher.feed_update(fake_bot, update)
    assert any("Auto-Reply Status" in text for text in sent_texts)
    # Escalation FSM state remained intact (was not swallowed as a reply).
    assert (
        await bot.dispatcher.storage.get_state(key)
        == EditReplyStates.waiting_for_reply.state
    )


@pytest.mark.asyncio
async def test_dispatcher_button_round_trip_mutates_store_and_can_auto_reply():
    """Simulate real callback button Updates through aiogram Dispatcher/Router."""
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-rt")
    ahmed_ig = ContactKey(
        workspace_id="ws-rt", platform="instagram", contact_id="ahmed_ig_1"
    )
    ahmed_tg = ContactKey(
        workspace_id="ws-rt", platform="telegram", contact_id="ahmed_tg_1"
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-rt",
            platform="instagram",
            contact_id="ahmed_ig_1",
            display_name="Ahmed",
            status="active",
        )
    )
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-rt",
            platform="telegram",
            contact_id="ahmed_tg_1",
            display_name="Ahmed",
            status="active",
        )
    )

    class _CallableFakeBot:
        id = 12345
        session = SimpleNamespace(closed=False, close=AsyncMock())
        set_my_commands = AsyncMock()
        edit_message_text = AsyncMock()

        async def __call__(self, method, request_timeout=None):
            if isinstance(method, SendMessage):
                return Message(
                    message_id=400,
                    date=datetime.now(UTC),
                    chat=Chat(id=111, type="private"),
                    text=method.text,
                )
            return True

    fake_bot = _CallableFakeBot()
    bot = TelegramEscalationBot(bot_token="123:test", bot=fake_bot, control_store=store)
    ig_plat_ref = bot.callback_refs.get_platform_ref("ws-rt", "instagram")
    ig_contact_ref = bot.callback_refs.get_contact_ref(ahmed_ig)

    def _cb_update(update_id: int, data: str) -> Update:
        return Update(
            update_id=update_id,
            callback_query=CallbackQuery(
                id=f"q{update_id}",
                from_user=User(id=111, is_bot=False, first_name="Ayoub"),
                chat_instance="ci-1",
                data=data,
                message=Message(
                    message_id=50,
                    date=datetime.now(UTC),
                    chat=Chat(id=111, type="private"),
                    text="Menu",
                ),
            ),
        )

    # 1. Global Pause button mutates store and overrides both platforms.
    await bot.dispatcher.feed_update(fake_bot, _cb_update(1, "ctrl:gl:1"))
    assert (await store.can_auto_reply(ahmed_ig)).reason == "global_paused"
    assert (await store.can_auto_reply(ahmed_tg)).reason == "global_paused"

    # 2. Global Resume restores both active contacts.
    await bot.dispatcher.feed_update(fake_bot, _cb_update(2, "ctrl:gl:0"))
    assert (await store.can_auto_reply(ahmed_ig)).allowed is True
    assert (await store.can_auto_reply(ahmed_tg)).allowed is True

    # 3. Pause Instagram button blocks IG only; TG stays allowed.
    await bot.dispatcher.feed_update(
        fake_bot, _cb_update(3, f"ctrl:pt:{ig_plat_ref}:1")
    )
    assert (await store.can_auto_reply(ahmed_ig)).reason == "platform_paused"
    assert (await store.can_auto_reply(ahmed_tg)).allowed is True

    # 4. Toggle Ahmed on Instagram while IG is paused -> saved_contact_status updates,
    #    effective reason stays platform_paused, and Ahmed on Telegram stays untouched.
    await bot.dispatcher.feed_update(
        fake_bot, _cb_update(4, f"ctrl:ct:{ig_contact_ref}:0")
    )
    dec_ig = await store.can_auto_reply(ahmed_ig)
    assert dec_ig.allowed is False
    assert dec_ig.reason == "platform_paused"
    assert dec_ig.saved_contact_status == "paused_manual"
    assert (await store.can_auto_reply(ahmed_tg)).allowed is True

    # 5. Resume Instagram -> Ahmed IG now blocked by his own contact_paused_manual!
    await bot.dispatcher.feed_update(
        fake_bot, _cb_update(5, f"ctrl:pt:{ig_plat_ref}:0")
    )
    dec_ig_after = await store.can_auto_reply(ahmed_ig)
    assert dec_ig_after.allowed is False
    assert dec_ig_after.reason == "contact_paused_manual"
    assert (await store.can_auto_reply(ahmed_tg)).allowed is True
