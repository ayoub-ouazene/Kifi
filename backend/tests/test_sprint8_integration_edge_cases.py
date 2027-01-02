"""Sprint 8 edge-case tests: disconnections, webhook retries, rate limits, callback recovery."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import SendMessage
from aiogram.types import Message

from live_adapters import (
    InMemoryAccountResolver,
    InMemoryBusinessConnectionStore,
    InMemoryConversationHistoryProvider,
    InMemoryDeduplicationStore,
    LiveMessagePipeline,
    OutboundSenderRegistry,
    PlatformDeliveryError,
    RateLimitedError,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
    TelegramBusinessSender,
    WhatsAppCloudSender,
)
from rag_bridge import DoneEvent, MessagePartEvent
from telegram_bot import (
    ContactKey,
    ContactRecord,
    EscalationAlert,
    InMemoryAutoReplyControlStore,
    InMemoryEscalationStateStore,
    InMemoryTelegramUpdateDedupStore,
    TelegramEscalationBot,
    TelegramWebhookHandler,
)
from telegram_bot.controls import render_contacts_list_view, render_platforms_view


def _callback(data: str, *, chat_id: int = 111, message_id: int = 88) -> SimpleNamespace:
    msg = MagicMock(spec=Message)
    msg.chat = SimpleNamespace(id=chat_id, type="private")
    msg.message_id = message_id
    msg.edit_text = AsyncMock()
    msg.edit_reply_markup = AsyncMock()
    msg.answer = AsyncMock()
    return SimpleNamespace(
        id=f"cb-{data}",
        data=data,
        from_user=SimpleNamespace(id=chat_id, first_name="Ayoub"),
        message=msg,
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_telegram_connection_disconnect_revocation_reconnect_and_retry_dedup():
    conn_store = InMemoryBusinessConnectionStore()
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="telegram",
        account_id="bc-edge-1",
        workspace_id="ws-1",
        persona_id="p-1",
    )
    dedup = InMemoryDeduplicationStore()
    controls = InMemoryAutoReplyControlStore()
    registry = OutboundSenderRegistry()
    rag_calls = 0

    class _FakeSender:
        async def send_reply_parts(self, ws, acc, cid, parts):
            return SimpleNamespace(
                platform="telegram",
                account_id=acc,
                contact_id=cid,
                sent_message_ids=["m-out-1"],
                parts_sent=len(parts),
                status="sent",
                error=None,
            )

    class _FakeRAG:
        async def stream_inference(self, req, timeout: float = 30.0):
            nonlocal rag_calls
            _ = timeout
            rag_calls += 1
            yield MessagePartEvent(request_id=req.request_id, text="Salam!", part_index=0)
            yield DoneEvent(request_id=req.request_id, tokens_used=10, confidence=0.95)

    registry.register("telegram", _FakeSender())
    pipeline = LiveMessagePipeline(
        account_resolver=resolver,
        dedup_store=dedup,
        control_store=controls,
        history_provider=InMemoryConversationHistoryProvider(),
        debouncer=SlidingWindowDebouncer(debounce_seconds=0.0, max_burst_messages=1),
        sender_registry=registry,
        rag_bridge=_FakeRAG(),
    )
    adapter = TelegramBusinessBotAdapter(
        bot_token="123456:BIZ_EDGE_TEST",
        on_incoming=pipeline.handle_incoming,
        connection_store=conn_store,
        resolve_owner_workspace=AsyncMock(return_value="ws-1"),
    )
    wh_dedup = InMemoryTelegramUpdateDedupStore()
    handler = adapter.create_business_webhook_handler(
        secret_token="biz_edge_secret_1",
        dedup_store=wh_dedup,
    )

    msg_update = {
        "update_id": 5002,
        "business_message": {
            "business_connection_id": "bc-edge-1",
            "message_id": 91,
            "date": 1767360000,
            "chat": {"id": 333444, "type": "private", "first_name": "Client"},
            "from": {"id": 333444, "is_bot": False, "first_name": "Client"},
            "text": "Salam?",
        },
    }

    # 1. Connect active connection with can_reply=True -> processed + deduplicated on retry
    await handler.handle_raw_update(
        "biz_edge_secret_1",
        {
            "update_id": 5001,
            "business_connection": {
                "id": "bc-edge-1",
                "user": {"id": 1001, "is_bot": False, "first_name": "Owner"},
                "user_chat_id": 1001,
                "date": 1767359990,
                "is_enabled": True,
                "rights": {"can_reply": True, "can_read_messages": True},
            },
        },
    )
    assert await handler.handle_raw_update("biz_edge_secret_1", msg_update) == "processed"
    await asyncio.sleep(0.05)
    assert await handler.handle_raw_update("biz_edge_secret_1", msg_update) == "duplicate"
    assert rag_calls == 1

    # 2. Disconnect connection -> further incoming messages ignored
    await handler.handle_raw_update(
        "biz_edge_secret_1",
        {
            "update_id": 5003,
            "business_connection": {
                "id": "bc-edge-1",
                "user": {"id": 1001, "is_bot": False, "first_name": "Owner"},
                "user_chat_id": 1001,
                "date": 1767360010,
                "is_enabled": False,
                "rights": {"can_reply": True},
            },
        },
    )
    await handler.handle_raw_update(
        "biz_edge_secret_1",
        {**msg_update, "update_id": 5004},
    )
    assert rag_calls == 1

    # 3. Reconnect without can_reply permission -> still blocked safely
    await handler.handle_raw_update(
        "biz_edge_secret_1",
        {
            "update_id": 5005,
            "business_connection": {
                "id": "bc-edge-1",
                "user": {"id": 1001, "is_bot": False, "first_name": "Owner"},
                "user_chat_id": 1001,
                "date": 1767360020,
                "is_enabled": True,
                "rights": {"can_reply": False},
            },
        },
    )
    await handler.handle_raw_update(
        "biz_edge_secret_1",
        {**msg_update, "update_id": 5006},
    )
    assert rag_calls == 1
    await pipeline.shutdown()
    await handler.close()


@pytest.mark.asyncio
async def test_bot_callback_recovery_after_full_instance_restart():
    store = InMemoryAutoReplyControlStore()
    store.link_chat(111, "ws-rec")
    ahmed = ContactKey(workspace_id="ws-rec", platform="telegram", contact_id="tg_901")
    store.seed_contact(
        ContactRecord(
            workspace_id="ws-rec",
            platform="telegram",
            contact_id="tg_901",
            display_name="Ahmed",
            status="active",
        )
    )

    esc_store = InMemoryEscalationStateStore()
    actions: list[str] = []

    async def on_action(res):
        actions.append(res.escalation_id)

    fake_bot1 = SimpleNamespace(
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=404))
    )
    bot1 = TelegramEscalationBot(
        bot_token="123456:RESTART_TEST",
        control_store=store,
        state_store=esc_store,
        on_escalation_action=on_action,
        bot=fake_bot1,  # type: ignore[arg-type]
    )

    # Instance 1 generates control keyboards AND sends an escalation card before restarting.
    overview = await store.get_overview("ws-rec")
    _plat_txt, plat_kb = render_platforms_view(overview, bot1.callback_refs)
    plat_cb_data = next(
        btn.callback_data
        for row in plat_kb.inline_keyboard
        for btn in row
        if btn.callback_data and "Telegram" in btn.text
    )
    _c_txt, c_kb = render_contacts_list_view(overview, "telegram", 0, bot1.callback_refs)
    contact_cb_data = c_kb.inline_keyboard[0][0].callback_data

    await bot1.send_escalation_alert(
        EscalationAlert(
            escalation_id="esc-restart-1",
            workspace_id="ws-rec",
            telegram_chat_id=111,
            platform="telegram",
            contact_name="Ahmed",
            contact_id="tg_901",
            incoming_messages=["Salam"],
            reason="Low confidence",
            confidence=0.35,
            suggested_draft="Merhba khoya!",
        )
    )

    # Simulate cold restart -> brand-new instance with empty in-memory ControlCallbackRefs & locks!
    fake_bot2 = SimpleNamespace(
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=405)),
        edit_message_text=AsyncMock(),
        edit_message_reply_markup=AsyncMock(),
    )
    bot2 = TelegramEscalationBot(
        bot_token="123456:RESTART_TEST",
        control_store=store,
        state_store=esc_store,
        on_escalation_action=on_action,
        bot=fake_bot2,  # type: ignore[arg-type]
    )
    assert bot2.callback_refs.resolve_contact_ref(contact_cb_data.split(":")[2]) is None

    # Old buttons tapped on restarted bot2 MUST recover automatically & mutate store!
    cb_contact = _callback(contact_cb_data, chat_id=111)
    await bot2._handle_control_callback(cb_contact)
    assert (await store.can_auto_reply(ahmed)).allowed is False

    cb_plat = _callback(plat_cb_data, chat_id=111)
    await bot2._handle_control_callback(cb_plat)
    assert "Telegram" in fake_bot2.edit_message_text.await_args.kwargs["text"]

    # Old escalation button on restarted bot2 also resolves once using persisted esc_store!
    state = FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=123, chat_id=111, user_id=111),
    )
    cb_esc = _callback("esc:ok:esc-restart-1", chat_id=111)
    await bot2._handle_escalation_callback(cb_esc, state)
    assert actions == ["esc-restart-1"]
    assert (await esc_store.get("esc-restart-1")).status == "resolved"


@pytest.mark.asyncio
async def test_telegram_and_whatsapp_outbound_rate_limit_and_window_recovery():
    # 1. TelegramBusinessSender converts TelegramForbiddenError / 24h error cleanly
    forbidden_bot = SimpleNamespace(
        send_chat_action=AsyncMock(),
        send_message=AsyncMock(
            side_effect=TelegramForbiddenError(
                method=SendMessage(chat_id=1, text="hi"),
                message="Forbidden: BUSINESS_CONNECTION_INVALID",
            )
        ),
    )
    tg_sender = TelegramBusinessSender(
        bot_token="123:test",
        typing_delay_min_s=0.0,
        typing_delay_max_s=0.0,
        bot=forbidden_bot,  # type: ignore[arg-type]
    )
    with pytest.raises(PlatformDeliveryError, match="revoked"):
        await tg_sender.send_reply_parts("ws-1", "bc-1", "999", ["Hi"])

    # 2. WhatsAppCloudSender retries 429 cleanly up to bound and surfaces RateLimitedError
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="whatsapp",
        account_id="pn-1",
        workspace_id="ws-1",
        persona_id="p-1",
        outbound_token="tok-1",
    )
    attempts = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, headers={"Retry-After": "2"}, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        wa_sender = WhatsAppCloudSender(
            account_resolver=resolver,
            max_retries=1,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        with pytest.raises(RateLimitedError) as exc_info:
            await wa_sender.send_reply_parts("ws-1", "pn-1", "213550000000", ["Hi"])
    assert attempts == 2 and exc_info.value.retry_after == 2

    # 3. Unknown / missing Escalation webhook update_id fails closed on dedup/type checks
    bot = TelegramEscalationBot(bot_token="123456:TEST_TOKEN")
    wh = TelegramWebhookHandler(
        bot_name="escalation",
        bot=bot._get_or_create_bot(),
        dispatcher=bot.dispatcher,
        secret_token="esc_secret_ok",
    )
    with pytest.raises(TypeError, match="update_id"):
        await wh.handle_raw_update("esc_secret_ok", {"message": {}})
    await bot.stop()
    await wh.close()


def test_deterministic_callback_ref_length_within_telegram_limit():
    from telegram_bot.auto_reply import ControlCallbackRefs

    reg = ControlCallbackRefs()
    long_contact = ContactKey(
        workspace_id="workspace-very-long-uuid-1234567890",
        platform="instagram",
        contact_id="ig_psid_" + ("9" * 64),
    )
    c_ref = reg.get_contact_ref(long_contact)
    p_ref = reg.get_platform_ref(long_contact.workspace_id, "instagram")
    assert len(f"ctrl:ct:{c_ref}:99".encode()) <= 64
    assert len(f"ctrl:cl:{p_ref}:99".encode()) <= 64
    assert datetime.now(UTC).tzinfo is UTC
