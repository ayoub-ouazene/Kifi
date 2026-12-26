"""Unit and integration tests for shared Telegram webhook transport (aiogram v3)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from live_adapters import (
    BUSINESS_ALLOWED_UPDATES,
    InMemoryAccountResolver,
    InMemoryBusinessConnectionStore,
    InMemoryConversationHistoryProvider,
    InMemoryDeduplicationStore,
    LiveMessagePipeline,
    OutboundSenderRegistry,
    OutgoingReplyResult,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
)
from rag_bridge import DoneEvent, MessagePartEvent
from telegram_bot import (
    ContactKey,
    ContactRecord,
    InMemoryAutoReplyControlStore,
    InMemoryTelegramUpdateDedupStore,
    TelegramBotConfigError,
    TelegramEscalationBot,
    TelegramWebhookAuthError,
    fetch_webhook_status,
    register_webhook,
    validate_secret_token_format,
    validate_webhook_url,
    verify_telegram_webhook_secret,
)


class _RecordingSender:
    def __init__(self, platform: str) -> None:
        self.platform = platform
        self.calls: list[tuple[str, str, str, list[str]]] = []

    async def send_reply_parts(
        self, workspace_id: str, account_id: str, contact_id: str, parts: list[str]
    ) -> OutgoingReplyResult:
        self.calls.append((workspace_id, account_id, contact_id, parts))
        return OutgoingReplyResult(
            platform=self.platform,  # type: ignore[arg-type]
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=[f"{self.platform}-1"],
            parts_sent=len(parts),
            status="sent",
        )


class _FakeRAGBridge:
    async def stream_inference(self, req, timeout: float = 30.0):
        yield MessagePartEvent(request_id=req.request_id, text="Salam!", part_index=0)
        yield DoneEvent(request_id=req.request_id, tokens_used=10, confidence=0.95)


def test_secret_token_format_and_header_verification():
    assert validate_secret_token_format("valid_Secret-123") == "valid_Secret-123"
    assert validate_secret_token_format("a" * 256) == "a" * 256

    for bad in ("", None, "bad:token", "has space", "a" * 257, "sym@bol!"):
        with pytest.raises(TelegramBotConfigError):
            validate_secret_token_format(bad)

    verify_telegram_webhook_secret("valid_Secret-123", "valid_Secret-123")

    for bad_hdr in (None, "", "wrong_Secret-123"):
        with pytest.raises(TelegramWebhookAuthError):
            verify_telegram_webhook_secret(bad_hdr, "valid_Secret-123")


def test_webhook_url_validation():
    assert (
        validate_webhook_url("https://api.example.org/webhooks/telegram/escalation")
        == "https://api.example.org/webhooks/telegram/escalation"
    )
    assert (
        validate_webhook_url("https://api.example.org:8443/webhooks/telegram/business")
        == "https://api.example.org:8443/webhooks/telegram/business"
    )
    for bad in (
        "",
        None,
        "http://api.example.org/webhooks/telegram",
        "https://api.example.org:8000/webhooks/telegram",
        "https:///missing-host",
    ):
        with pytest.raises(TelegramBotConfigError):
            validate_webhook_url(bad)


@pytest.mark.asyncio
async def test_register_and_fetch_webhook_for_both_bots():
    esc_bot_api = MagicMock()
    esc_bot_api.set_webhook = AsyncMock()
    esc_bot_api.get_webhook_info = AsyncMock(
        return_value=SimpleNamespace(
            url="https://api.example.org/webhooks/telegram/escalation",
            pending_update_count=2,
            last_error_date=None,
            last_error_message=None,
            max_connections=40,
            allowed_updates=["message", "callback_query"],
            has_custom_certificate=False,
        )
    )
    esc = TelegramEscalationBot(
        bot_token="123:esc",
        control_store=InMemoryAutoReplyControlStore(),
        bot=esc_bot_api,
    )
    esc_updates = esc.resolve_allowed_updates()
    assert "message" in esc_updates and "callback_query" in esc_updates

    res_esc = await esc.register_escalation_webhook(
        url="https://api.example.org/webhooks/telegram/escalation",
        secret_token="esc_secret_123",
        max_connections=25,
        drop_pending_updates=False,
    )
    assert res_esc["ok"] is True
    esc_bot_api.set_webhook.assert_awaited_once_with(
        url="https://api.example.org/webhooks/telegram/escalation",
        secret_token="esc_secret_123",
        allowed_updates=esc_updates,
        max_connections=25,
        drop_pending_updates=False,
    )

    info = await fetch_webhook_status(esc_bot_api)
    assert info.pending_update_count == 2
    assert info.max_connections == 40

    biz_bot_api = MagicMock()
    biz_bot_api.set_webhook = AsyncMock()
    biz = TelegramBusinessBotAdapter(bot_token="456:biz", bot=biz_bot_api)
    await biz.register_business_webhook(
        url="https://api.example.org/webhooks/telegram/business",
        secret_token="biz_secret_456",
        max_connections=40,
        drop_pending_updates=True,
    )
    biz_bot_api.set_webhook.assert_awaited_once_with(
        url="https://api.example.org/webhooks/telegram/business",
        secret_token="biz_secret_456",
        allowed_updates=BUSINESS_ALLOWED_UPDATES,
        max_connections=40,
        drop_pending_updates=True,
    )

    # Low-level helper rejects invalid port.
    with pytest.raises(TelegramBotConfigError):
        await register_webhook(
            biz_bot_api,
            "https://api.example.org:9000/hook",
            "biz_secret_456",
            BUSINESS_ALLOWED_UPDATES,
        )


@pytest.mark.asyncio
async def test_escalation_webhook_raw_status_callback_and_dedup():
    control_store = InMemoryAutoReplyControlStore()
    control_store.link_chat(777, "ws-1")
    control_store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="instagram",
            contact_id="ig-u1",
            display_name="Ahmed",
            status="active",
        )
    )

    fake_bot = MagicMock()
    fake_bot.id = 12345
    fake_bot.session = SimpleNamespace(closed=False, close=AsyncMock())
    fake_bot.delete_webhook = AsyncMock(return_value=True)
    fake_bot.edit_message_text = AsyncMock()
    # aiogram Bot.__call__ intercepts TelegramMethod calls from msg.answer / callback.answer
    sent_calls: list = []

    async def fake_call(method, request_timeout=None):
        sent_calls.append(method)
        return True

    fake_bot.side_effect = fake_call
    fake_bot.__call__ = AsyncMock(side_effect=fake_call)

    esc = TelegramEscalationBot(
        bot_token="123:esc",
        control_store=control_store,
        bot=fake_bot,
    )
    dedup = InMemoryTelegramUpdateDedupStore()
    handler = esc.create_escalation_webhook_handler(
        secret_token="esc_secret_token_abc",
        dedup_store=dedup,
        delete_webhook_on_shutdown=False,
    )

    status_update = {
        "update_id": 1001,
        "message": {
            "message_id": 1,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": {"id": 777, "type": "private"},
            "from": {"id": 777, "is_bot": False, "first_name": "Ayoub"},
            "text": "/status",
            "entities": [{"offset": 0, "length": 7, "type": "bot_command"}],
        },
    }

    with pytest.raises(TelegramWebhookAuthError):
        await handler.handle_raw_update("wrong", status_update)

    assert (
        await handler.handle_raw_update("esc_secret_token_abc", status_update)
        == "processed"
    )
    # Duplicate update_id on same bot is ignored.
    assert (
        await handler.handle_raw_update("esc_secret_token_abc", status_update)
        == "duplicate"
    )
    assert len(sent_calls) == 1

    # Same update_id on a DIFFERENT bot name is NOT blocked.
    assert await dedup.mark_seen_if_new("business", 1001) is True

    # Callback query button tap ("Pause All": ctrl:gl:1) mutates AutoReplyControlStore!
    callback_update = {
        "update_id": 1002,
        "callback_query": {
            "id": "cb-1",
            "from": {"id": 777, "is_bot": False, "first_name": "Ayoub"},
            "chat_instance": "ci-1",
            "data": "ctrl:gl:1",
            "message": {
                "message_id": 2,
                "date": int(datetime.now(UTC).timestamp()),
                "chat": {"id": 777, "type": "private"},
                "text": "Status",
            },
        },
    }
    assert (
        await handler.handle_raw_update("esc_secret_token_abc", callback_update)
        == "processed"
    )
    decision = await control_store.can_auto_reply(
        ContactKey(workspace_id="ws-1", platform="instagram", contact_id="ig-u1")
    )
    assert decision.allowed is False and decision.reason == "global_paused"

    # Shutdown closes session WITHOUT deleting webhook when delete_webhook_on_shutdown=False.
    await handler.close()
    fake_bot.delete_webhook.assert_not_awaited()
    fake_bot.session.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_business_webhook_raw_connection_message_echo_and_dedup():
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="telegram",
        account_id="bc-wh-1",
        workspace_id="ws-1",
        persona_id="p-1",
    )
    control_store = InMemoryAutoReplyControlStore()
    registry = OutboundSenderRegistry()
    tg_sender = _RecordingSender("telegram")
    registry.register("telegram", tg_sender)
    debouncer = SlidingWindowDebouncer(debounce_seconds=0.04, max_burst_messages=5)
    pipeline = LiveMessagePipeline(
        account_resolver=resolver,
        dedup_store=InMemoryDeduplicationStore(),
        control_store=control_store,
        history_provider=InMemoryConversationHistoryProvider(),
        debouncer=debouncer,
        sender_registry=registry,
        rag_bridge=_FakeRAGBridge(),
    )

    fake_bot = MagicMock()
    fake_bot.id = 99999
    fake_bot.session = SimpleNamespace(closed=False, close=AsyncMock())
    fake_bot.delete_webhook = AsyncMock(return_value=True)

    biz = TelegramBusinessBotAdapter(
        bot_token="456:biz",
        on_incoming=pipeline.handle_incoming,
        connection_store=InMemoryBusinessConnectionStore(),
        resolve_owner_workspace=lambda _uid, _cid: _async_val("ws-1"),
        bot=fake_bot,
    )
    handler = biz.create_business_webhook_handler(
        secret_token="biz_secret_token_xyz",
        delete_webhook_on_shutdown=False,
    )
    assert handler.allowed_updates == BUSINESS_ALLOWED_UPDATES

    now_ts = int(datetime.now(UTC).timestamp())
    conn_update = {
        "update_id": 2001,
        "business_connection": {
            "id": "bc-wh-1",
            "user": {"id": 1001, "is_bot": False, "first_name": "Owner"},
            "user_chat_id": 1001,
            "date": now_ts,
            "is_enabled": True,
            "rights": {"can_reply": True, "can_read_messages": True},
        },
    }
    echo_update = {
        "update_id": 2002,
        "business_message": {
            "message_id": 10,
            "date": now_ts,
            "business_connection_id": "bc-wh-1",
            "chat": {"id": 555, "type": "private", "first_name": "Client"},
            "from": {"id": 1001, "is_bot": False, "first_name": "Owner"},
            "text": "owner self echo",
        },
    }
    inbound_update = {
        "update_id": 2003,
        "business_message": {
            "message_id": 11,
            "date": now_ts,
            "business_connection_id": "bc-wh-1",
            "chat": {"id": 555, "type": "private", "first_name": "Client"},
            "from": {"id": 555, "is_bot": False, "first_name": "Client"},
            "text": "Salam khoya!",
        },
    }

    try:
        assert (
            await handler.handle_raw_update("biz_secret_token_xyz", conn_update)
            == "processed"
        )
        stored = await biz.connection_store.get_connection("bc-wh-1")
        assert stored is not None and stored.can_reply is True

        assert (
            await handler.handle_raw_update("biz_secret_token_xyz", echo_update)
            == "processed"
        )
        assert (
            await handler.handle_raw_update("biz_secret_token_xyz", inbound_update)
            == "processed"
        )
        assert (
            await handler.handle_raw_update("biz_secret_token_xyz", inbound_update)
            == "duplicate"
        )

        import asyncio

        await asyncio.sleep(0.12)
        assert len(tg_sender.calls) == 1
        assert tg_sender.calls[0][1] == "bc-wh-1"
        assert tg_sender.calls[0][3] == ["Salam!"]
    finally:
        await pipeline.shutdown()
        await handler.close()

    fake_bot.delete_webhook.assert_not_awaited()
    fake_bot.session.close.assert_awaited_once()


async def _async_val(val):
    return val
