"""Unit and integration tests for backend/live_adapters (no Reddit)."""

import asyncio
import base64
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import CommandObject
from aiogram.methods import SendMessage
from pydantic import ValidationError
from telethon.errors import FloodWaitError

from live_adapters import (
    BUSINESS_ALLOWED_UPDATES,
    BUSINESS_BOT_COMMANDS,
    MAX_TELEGRAM_MESSAGE_LENGTH,
    WHATSAPP_MAX_MESSAGE_LENGTH,
    EscalationContext,
    IncomingMessageEvent,
    InMemoryAccountResolver,
    InMemoryBusinessConnectionStore,
    InMemoryConversationHistoryProvider,
    InMemoryDeduplicationStore,
    InMemoryMetaChannelConnectionStore,
    InMemoryTelegramChatIdProvider,
    LiveAdaptersConfig,
    LiveMessagePipeline,
    MessagingWindowExpiredError,
    MetaChannelOAuthClient,
    MetaChannelOAuthError,
    MetaGraphSender,
    OutboundSenderRegistry,
    OutgoingReplyResult,
    PlatformDeliveryError,
    RateLimitedError,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
    TelegramBusinessSender,
    TelegramLiveListener,
    TelegramLiveSender,
    WebhookSignatureError,
    WebhookVerificationError,
    WhatsAppCloudSender,
    build_meta_data_deletion_response,
    build_whatsapp_recipient_field,
    is_bsuid,
    list_onboarding_specs,
    list_pre_launch_checklist,
    parse_instagram_webhook_payload,
    parse_messenger_webhook_payload,
    parse_meta_webhook_payload,
    parse_whatsapp_webhook_payload,
    split_telegram_text,
    split_utf8_bytes,
    split_whatsapp_text,
    verify_and_parse_meta_signed_request,
    verify_meta_webhook_challenge,
    verify_webhook_challenge,
    verify_webhook_signature,
)
from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    MessagePartEvent,
    TokenEvent,
)
from telegram_bot import (
    ContactKey,
    ContactRecord,
    EscalationActionResult,
    InMemoryAutoReplyControlStore,
)


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class _FakeRAGBridge:
    def __init__(self, events_fn):
        self._events_fn = events_fn
        self.requests = []

    async def stream_inference(self, req, timeout: float = 30.0):
        self.requests.append(req)
        for ev in self._events_fn(req):
            yield ev


class _RecordingSender:
    def __init__(self, platform: str):
        self.platform = platform
        self.calls = []

    async def send_reply_parts(
        self, workspace_id: str, account_id: str, contact_id: str, parts: list[str]
    ) -> OutgoingReplyResult:
        self.calls.append((workspace_id, account_id, contact_id, parts))
        return OutgoingReplyResult(
            platform=self.platform,  # type: ignore[arg-type]
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=[f"{self.platform}-m-{i}" for i in range(len(parts))],
            parts_sent=len(parts),
            status="sent",
        )


def test_reddit_is_rejected_and_onboarding_specs_are_complete():
    with pytest.raises(ValidationError):
        IncomingMessageEvent(
            workspace_id="ws-1",
            platform="reddit",  # type: ignore[arg-type]
            account_id="acc-1",
            contact_id="u-1",
            contact_name="User",
            message_id="m-1",
            text="hi",
            timestamp=datetime.now(UTC),
        )

    specs = list_onboarding_specs()
    platforms = {s.platform for s in specs}
    assert platforms == {"telegram", "instagram", "messenger", "whatsapp"}
    assert len(specs) == 5  # TG business_bot + TG mtproto + Messenger + IG + WhatsApp
    for spec in specs:
        assert spec.account_requirement.strip()
        assert len(spec.setup_steps) >= 2
        assert len(spec.known_limits) >= 2
        assert "reddit" not in spec.model_dump_json().lower()

    ig_spec = next(s for s in specs if s.platform == "instagram")
    assert "Allow access to messages" in " ".join(ig_spec.setup_steps)
    assert ig_spec.note_for_launch is not None

    wa_spec = next(s for s in specs if s.platform == "whatsapp")
    assert "Coexistence" in " ".join(wa_spec.setup_steps)
    assert "1,000 free service messages" in " ".join(wa_spec.known_limits)
    assert "Billing Hub" in " ".join(wa_spec.known_limits)

    tg_biz = next(
        s for s in specs if s.platform == "telegram" and s.mode == "business_bot"
    )
    assert "Chat Automation" in " ".join(tg_biz.setup_steps)
    assert "Reply to Messages" in " ".join(tg_biz.setup_steps)
    assert "Secretary Mode" in (tg_biz.note_for_launch or "")
    assert "Privacy Policy URL" in (tg_biz.note_for_launch or "")

    checklist = list_pre_launch_checklist()
    checklist_ids = {item.id for item in checklist}
    assert {
        "meta-privacy-policy",
        "meta-terms-of-service",
        "meta-user-data-deletion",
        "meta-live-mode-webhooks",
        "meta-app-review",
        "whatsapp-billing-hub",
        "telegram-privacy-policy",
    }.issubset(checklist_ids)


def test_meta_webhook_challenge_and_signature_verification():
    assert (
        verify_webhook_challenge(
            "subscribe", "my-verify-tok", "12345", expected_token="my-verify-tok"
        )
        == "12345"
    )
    with pytest.raises(WebhookVerificationError):
        verify_webhook_challenge(
            "subscribe", "wrong-tok", "12345", expected_token="my-verify-tok"
        )
    with pytest.raises(WebhookVerificationError):
        verify_webhook_challenge(
            "unsubscribe", "my-verify-tok", "12345", expected_token="my-verify-tok"
        )

    secret = "meta-app-secret-placeholder"
    raw = b'{"object": "instagram", "entry": []}'
    sig = _sign(raw, secret)
    verify_webhook_signature(raw, sig, secret)

    reserialized = json.dumps(json.loads(raw), separators=(",", ":")).encode("utf-8")
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(reserialized, sig, secret)
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(raw, None, secret)
    with pytest.raises(WebhookSignatureError):
        verify_webhook_signature(raw, sig, "wrong-secret")


@pytest.mark.asyncio
async def test_parse_meta_webhook_messenger_and_instagram_filters_noise():
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="messenger", account_id="page-1", workspace_id="ws-1", persona_id="p-1"
    )
    resolver.register_account(
        platform="instagram", account_id="ig-1", workspace_id="ws-1", persona_id="p-1"
    )

    fb_payload = {
        "object": "page",
        "entry": [
            {
                "messaging": [
                    {
                        "sender": {"id": "user-1", "name": "Karim"},
                        "recipient": {"id": "page-1"},
                        "timestamp": 1700000000000,
                        "message": {"mid": "m1", "text": "سلام خويا 🔥"},
                    },
                    {
                        "sender": {"id": "page-1"},
                        "recipient": {"id": "user-1"},
                        "message": {"mid": "m2", "is_echo": True, "text": "echo"},
                    },
                    {"delivery": {"mids": ["m1"]}},
                    {"read": {"watermark": 1700000000000}},
                    {"reaction": {"mid": "m1", "action": "react"}},
                    {"messaging_handovers": {"handoff_reason": "user_requested"}},
                    {
                        "sender": {"id": "user-2"},
                        "recipient": {"id": "unmapped-page"},
                        "message": {"mid": "m3", "text": "skip"},
                    },
                ]
            }
        ],
    }
    fb_events = await parse_meta_webhook_payload(fb_payload, resolver)
    assert len(fb_events) == 1
    assert fb_events[0].platform == "messenger"
    assert fb_events[0].text == "سلام خويا 🔥"

    ig_payload = {
        "object": "instagram",
        "entry": [
            {
                "messaging": [
                    {
                        "sender": {"id": "ig-user-9", "username": "ahmed.ig"},
                        "recipient": {"id": "ig-1"},
                        "timestamp": 1700000100000,
                        "message": {
                            "mid": "ig-m1",
                            "text": "Chhal hada?",
                            "reply_to": {
                                "story": {"id": "story-7", "url": "https://ig/s"}
                            },
                            "attachments": [
                                {"type": "ig_post", "payload": {"url": "https://ig/p"}}
                            ],
                        },
                    },
                    {
                        "sender": {"id": "ig-user-9"},
                        "recipient": {"id": "ig-1"},
                        "message": {
                            "mid": "ig-m2",
                            "attachments": [{"type": "ig_post"}],
                        },
                    },
                ]
            }
        ],
    }
    ig_events = await parse_meta_webhook_payload(ig_payload, resolver)
    assert len(ig_events) == 1
    assert ig_events[0].reply_to_id == "story-7"
    assert ig_events[0].attachments[0]["type"] == "ig_post"


@pytest.mark.asyncio
async def test_meta_sender_dual_base_urls_1000_byte_split_and_errors():
    # 1. Verify Arabic/Darija text splits strictly <= 1000 UTF-8 bytes.
    long_arabic = " ".join(["سلام خويا واش راك"] * 80)
    assert len(long_arabic.encode("utf-8")) > 1000
    parts = split_utf8_bytes(long_arabic, 1000)
    assert len(parts) >= 2
    assert all(len(p.encode("utf-8")) <= 1000 for p in parts)

    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="instagram",
        account_id="ig-1",
        workspace_id="ws-1",
        persona_id="p-1",
        outbound_token="tok-ig",
        meta_auth_mode="instagram_login",
    )
    resolver.register_account(
        platform="messenger",
        account_id="page-1",
        workspace_id="ws-1",
        persona_id="p-1",
        outbound_token="tok-fb",
        meta_auth_mode="facebook_page",
    )

    urls: list[str] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"message_id": f"mid_{len(urls)}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        ig_sender = MetaGraphSender(
            platform="instagram",
            account_resolver=resolver,
            graph_api_version="v27.0",
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        res_ig = await ig_sender.send_reply_parts("ws-1", "ig-1", "u-1", [long_arabic])
        assert res_ig.parts_sent == len(parts)
        assert all(
            u.startswith("https://graph.instagram.com/v27.0/ig-1/messages")
            for u in urls
        )

        urls.clear()
        fb_sender = MetaGraphSender(
            platform="messenger",
            account_resolver=resolver,
            graph_api_version="v27.0",
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        await fb_sender.send_reply_parts("ws-1", "page-1", "u-2", ["Salam"])
        assert all(
            u.startswith("https://graph.facebook.com/v27.0/page-1/messages")
            for u in urls
        )

    # 2. Business Agent ownership error (code=100, subcode=2534037) -> PlatformDeliveryError, 0 retries.
    ba_attempts = 0

    def ba_handler(request: httpx.Request) -> httpx.Response:
        nonlocal ba_attempts
        if json.loads(request.content).get("sender_action") == "typing_on":
            return httpx.Response(200, json={})
        ba_attempts += 1
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 100,
                    "error_subcode": 2534037,
                    "message": "Thread owned by agent",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ba_handler)) as client:
        sender = MetaGraphSender(
            platform="instagram",
            account_resolver=resolver,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            max_retries=3,
            client=client,
        )
        with pytest.raises(PlatformDeliveryError) as exc_info:
            await sender.send_reply_parts("ws-1", "ig-1", "u-1", ["Hi"])
    assert "2534037" in str(exc_info.value)
    assert ba_attempts == 1

    # 3. 24-hour messaging window error -> MessagingWindowExpiredError, 0 retries.
    win_attempts = 0

    def win_handler(request: httpx.Request) -> httpx.Response:
        nonlocal win_attempts
        if json.loads(request.content).get("sender_action") == "typing_on":
            return httpx.Response(200, json={})
        win_attempts += 1
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 10,
                    "error_subcode": 2018278,
                    "message": "outside the allowed window",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(win_handler)) as client:
        sender = MetaGraphSender(
            platform="messenger",
            account_resolver=resolver,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            max_retries=3,
            client=client,
        )
        with pytest.raises(MessagingWindowExpiredError):
            await sender.send_reply_parts("ws-1", "page-1", "u-1", ["Hi"])
    assert win_attempts == 1

    # 4. Bounded 429 retry -> RateLimitedError.
    rate_attempts = 0

    def rate_handler(request: httpx.Request) -> httpx.Response:
        nonlocal rate_attempts
        if json.loads(request.content).get("sender_action") == "typing_on":
            return httpx.Response(200, json={})
        rate_attempts += 1
        return httpx.Response(429, headers={"Retry-After": "4"}, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(rate_handler)) as client:
        sender = MetaGraphSender(
            platform="instagram",
            account_resolver=resolver,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            max_retries=1,
            client=client,
        )
        with pytest.raises(RateLimitedError) as rl:
            await sender.send_reply_parts("ws-1", "ig-1", "u-1", ["Hi"])
    assert rate_attempts == 2 and rl.value.retry_after == 4


@pytest.mark.asyncio
async def test_telegram_business_bot_connection_isolation_and_sender():
    assert BUSINESS_ALLOWED_UPDATES == [
        "message",
        "business_connection",
        "business_message",
        "edited_business_message",
        "deleted_business_messages",
    ]

    conn_store = InMemoryBusinessConnectionStore()
    received: list[IncomingMessageEvent] = []

    async def on_inc(ev: IncomingMessageEvent) -> None:
        received.append(ev)

    async def resolve_ws(owner_id: int, _user_chat_id: int) -> str | None:
        return {1001: "ws-A", 2002: "ws-B"}.get(owner_id)

    adapter = TelegramBusinessBotAdapter(
        bot_token="123:biz",
        on_incoming=on_inc,
        connection_store=conn_store,
        resolve_owner_workspace=resolve_ws,
    )

    def _bc(cid: str, uid: int, *, enabled: bool = True, can_reply: bool = True):
        return SimpleNamespace(
            id=cid,
            user=SimpleNamespace(id=uid),
            user_chat_id=uid,
            is_enabled=enabled,
            can_reply=can_reply,
            rights=None,
        )

    await adapter.handle_business_connection(
        _bc("bc-A", 1001, enabled=True, can_reply=True)
    )
    await adapter.handle_business_connection(
        _bc("bc-B", 2002, enabled=True, can_reply=True)
    )
    await adapter.handle_business_connection(
        _bc("bc-no-reply", 1001, enabled=True, can_reply=False)
    )

    def _bmsg(cid: str, sender_id: int, chat_id: int, mid: int, text: str):
        return SimpleNamespace(
            business_connection_id=cid,
            from_user=SimpleNamespace(
                id=sender_id, first_name="Client", last_name="", username=None
            ),
            chat=SimpleNamespace(
                id=chat_id,
                type="private",
                first_name="Client",
                last_name="",
                username=None,
            ),
            message_id=mid,
            text=text,
            date=datetime.now(UTC),
            reply_to_message=None,
        )

    # Owner self-sent message MUST be ignored!
    assert (
        await adapter.handle_business_message(_bmsg("bc-A", 1001, 555, 1, "my reply"))
        is None
    )
    # Connection without can_reply MUST be ignored!
    assert (
        await adapter.handle_business_message(_bmsg("bc-no-reply", 555, 555, 2, "hi"))
        is None
    )
    # Same contact chat_id=555 on TWO different business connections stays strictly isolated!
    ev_a = await adapter.handle_business_message(_bmsg("bc-A", 555, 555, 3, "hi A"))
    ev_b = await adapter.handle_business_message(_bmsg("bc-B", 555, 555, 4, "hi B"))
    assert (
        ev_a is not None and ev_a.workspace_id == "ws-A" and ev_a.account_id == "bc-A"
    )
    assert (
        ev_b is not None and ev_b.workspace_id == "ws-B" and ev_b.account_id == "bc-B"
    )
    assert len(received) == 2

    # Disabling connection stops further messages.
    await adapter.handle_business_connection(
        _bc("bc-A", 1001, enabled=False, can_reply=True)
    )
    assert (
        await adapter.handle_business_message(_bmsg("bc-A", 555, 555, 5, "after off"))
        is None
    )

    # Outbound sender MUST always pass business_connection_id.
    fake_bot = MagicMock()
    fake_bot.send_chat_action = AsyncMock()
    fake_bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=88))
    sender = TelegramBusinessSender(
        bot=fake_bot, typing_delay_min_s=0.0, typing_delay_max_s=0.0
    )
    res = await sender.send_reply_parts("ws-A", "bc-A", "555", ["Salam!"])
    assert res.status == "sent" and res.sent_message_ids == ["88"]
    assert fake_bot.send_message.await_args.kwargs["business_connection_id"] == "bc-A"
    assert fake_bot.send_message.await_args.kwargs["chat_id"] == 555

    # TelegramForbiddenError -> PlatformDeliveryError; window error -> MessagingWindowExpiredError.
    fake_bot.send_message = AsyncMock(
        side_effect=TelegramForbiddenError(
            method=SendMessage(chat_id=555, text="x"), message="revoked"
        )
    )
    with pytest.raises(PlatformDeliveryError):
        await sender.send_reply_parts("ws-A", "bc-A", "555", ["x"])

    fake_bot.send_message = AsyncMock(
        side_effect=TelegramBadRequest(
            method=SendMessage(chat_id=555, text="x"), message="BUSINESS_PEER_INVALID"
        )
    )
    with pytest.raises(MessagingWindowExpiredError):
        await sender.send_reply_parts("ws-A", "bc-A", "555", ["x"])


@pytest.mark.asyncio
async def test_telegram_mtproto_listener_guards_and_sender_floodwait():
    received: list[IncomingMessageEvent] = []

    async def on_inc(ev: IncomingMessageEvent) -> None:
        received.append(ev)

    listener = TelegramLiveListener(on_incoming=on_inc)

    def _ev(*, out=False, is_private=True, bot=False, action=None, text="Salam"):
        sender = SimpleNamespace(
            id=55, first_name="Karim", last_name="DZ", bot=bot, username="kdz"
        )
        msg = SimpleNamespace(
            id=101,
            raw_text=text,
            text=text,
            action=action,
            date=datetime(2026, 12, 23, 10, 0, tzinfo=UTC),
            reply_to_msg_id=99,
        )
        return SimpleNamespace(
            out=out,
            is_private=is_private,
            sender_id=55,
            chat_id=55,
            message=msg,
            get_sender=AsyncMock(return_value=sender),
        )

    assert (
        await listener.handle_new_message(
            _ev(out=True), workspace_id="w", account_id="a"
        )
        is None
    )
    assert (
        await listener.handle_new_message(
            _ev(is_private=False), workspace_id="w", account_id="a"
        )
        is None
    )
    assert (
        await listener.handle_new_message(
            _ev(bot=True), workspace_id="w", account_id="a"
        )
        is None
    )
    assert (
        await listener.handle_new_message(
            _ev(action=object()), workspace_id="w", account_id="a"
        )
        is None
    )
    assert (
        await listener.handle_new_message(
            _ev(text="  "), workspace_id="w", account_id="a"
        )
        is None
    )
    ok = await listener.handle_new_message(
        _ev(text="Salam khoya"), workspace_id="w", account_id="a"
    )
    assert ok is not None and ok.contact_name == "Karim DZ" and len(received) == 1

    class _FakeClient:
        @asynccontextmanager
        async def action(self, _entity, _kind):
            yield

        async def send_message(self, _entity, _text):
            raise FloodWaitError(request=None, capture=12)

    sender = TelegramLiveSender(
        client_provider=lambda _w, _a: _FakeClient(),
        typing_delay_min_s=0.0,
        typing_delay_max_s=0.0,
    )
    with pytest.raises(RateLimitedError) as exc_info:
        await sender.send_reply_parts("w", "a", "55", ["Salam"])
    assert exc_info.value.retry_after == 12


@pytest.mark.asyncio
async def test_pipeline_dedup_burst_merge_gate_isolation_and_escalation():
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="instagram", account_id="ig-1", workspace_id="ws-1", persona_id="p-1"
    )
    resolver.register_account(
        platform="telegram", account_id="bc-1", workspace_id="ws-1", persona_id="p-1"
    )

    control_store = InMemoryAutoReplyControlStore()
    ahmed_tg = ContactKey(
        workspace_id="ws-1", platform="telegram", contact_id="ahmed-tg"
    )
    control_store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="instagram",
            contact_id="ahmed-ig",
            display_name="Ahmed",
            status="paused_manual",
        )
    )
    control_store.seed_contact(
        ContactRecord(
            workspace_id="ws-1",
            platform="telegram",
            contact_id="ahmed-tg",
            display_name="Ahmed",
            status="active",
        )
    )

    history = InMemoryConversationHistoryProvider()
    history.seed_history(
        ahmed_tg,
        [
            {
                "sender": "Ayoub",
                "text": "Mrahba",
                "timestamp": "2026-12-23T10:00:00+00:00",
            }
        ],
    )
    dedup = InMemoryDeduplicationStore()
    debouncer = SlidingWindowDebouncer(debounce_seconds=0.06, max_burst_messages=10)
    registry = OutboundSenderRegistry()
    tg_sender = _RecordingSender("telegram")
    ig_sender = _RecordingSender("instagram")
    registry.register("telegram", tg_sender)
    registry.register("instagram", ig_sender)

    chat_ids = InMemoryTelegramChatIdProvider()
    chat_ids.link("ws-1", 777001)
    bot_alerts = []
    fake_bot = SimpleNamespace(
        send_escalation_alert=AsyncMock(side_effect=lambda a: bot_alerts.append(a) or 1)
    )

    def _rag_events(req):
        last_text = req.conversation_history[-1]["text"]
        if "ccp" in last_text.lower():
            yield EscalateEvent(
                request_id=req.request_id, reason="Financial", confidence=0.3
            )
        elif "err" in last_text.lower():
            yield ErrorEvent(request_id=req.request_id, code="BOOM", message="fail")
        else:
            yield TokenEvent(request_id=req.request_id, chunk="ignored ")
            yield MessagePartEvent(
                request_id=req.request_id, text="Second", part_index=1
            )
            yield MessagePartEvent(
                request_id=req.request_id, text="First", part_index=0
            )
            yield DoneEvent(request_id=req.request_id, tokens_used=20, confidence=0.95)

    rag = _FakeRAGBridge(_rag_events)
    pipeline = LiveMessagePipeline(
        account_resolver=resolver,
        dedup_store=dedup,
        control_store=control_store,
        history_provider=history,
        debouncer=debouncer,
        sender_registry=registry,
        rag_bridge=rag,
        escalation_bot=fake_bot,
        telegram_chat_id_provider=chat_ids,
    )

    def _make_ev(
        platform: str, account_id: str, contact_id: str, mid: str, text: str
    ) -> IncomingMessageEvent:
        return IncomingMessageEvent(
            workspace_id="ws-1",
            platform=platform,  # type: ignore[arg-type]
            account_id=account_id,
            contact_id=contact_id,
            contact_name="Ahmed",
            message_id=mid,
            text=text,
            timestamp=datetime.now(UTC),
        )

    try:
        # 1. Pre-debounce gate blocks Ahmed on Instagram; RAG not called.
        assert (
            await pipeline.handle_incoming(
                _make_ev("instagram", "ig-1", "ahmed-ig", "m-ig-1", "slm")
            )
            is False
        )
        assert rag.requests == []

        # 2. Rapid 3-message burst for Ahmed on Telegram + duplicate dropped.
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-1", "slm")
            )
            is True
        )
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-1", "slm")
            )
            is False
        )
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-2", "cv?")
            )
            is True
        )
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-3", "win rak")
            )
            is True
        )
        await asyncio.sleep(0.15)
        assert len(rag.requests) == 1
        assert rag.requests[0].conversation_history[-1]["text"] == "slm\ncv?\nwin rak"
        assert tg_sender.calls[0][3] == ["First", "Second"]

        # 3. Post-debounce cancellation: pause mid-debounce -> RAG NOT called!
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-4", "alo")
            )
            is True
        )
        await control_store.set_contact_status(ahmed_tg, "paused_manual")
        await asyncio.sleep(0.15)
        assert len(rag.requests) == 1

        # 4. Resume and trigger EscalateEvent -> alert sent to Escalation Bot, NO auto-reply.
        await control_store.set_contact_status(ahmed_tg, "active")
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-5", "ccp please")
            )
            is True
        )
        await asyncio.sleep(0.15)
        assert len(bot_alerts) == 1 and len(tg_sender.calls) == 1

        # 5. ErrorEvent fails closed.
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-6", "err now")
            )
            is True
        )
        await asyncio.sleep(0.15)
        assert len(tg_sender.calls) == 1

        # 6. Escalation Approve & Edit helpers reuse OutboundSenderRegistry.
        ctx = EscalationContext(
            escalation_id="esc-1",
            workspace_id="ws-1",
            platform="instagram",
            account_id="ig-1",
            contact_id="ahmed-ig",
            suggested_draft="Draft reply",
        )
        res_ok = await pipeline.handle_escalation_action(
            EscalationActionResult(
                escalation_id="esc-1", action="approve", acted_by_chat_id=777001
            ),
            ctx,
        )
        assert res_ok is not None and ig_sender.calls[-1][3] == ["Draft reply"]
        res_edit = await pipeline.handle_escalation_action(
            EscalationActionResult(
                escalation_id="esc-1",
                action="edit",
                custom_reply_text="Custom!",
                acted_by_chat_id=777001,
            ),
            ctx,
        )
        assert res_edit is not None and ig_sender.calls[-1][3] == ["Custom!"]

        # 7. Clean shutdown cancels pending debounce timer.
        assert (
            await pipeline.handle_incoming(
                _make_ev("telegram", "bc-1", "ahmed-tg", "m-7", "pending")
            )
            is True
        )
    finally:
        await pipeline.shutdown()
    await asyncio.sleep(0.1)
    assert len(rag.requests) == 3


@pytest.mark.asyncio
async def test_telegram_business_bot_api90_rights_warnings_and_limits(caplog):
    conn_store = InMemoryBusinessConnectionStore()

    async def resolve_ws(owner_id: int, _user_chat_id: int) -> str | None:
        return "ws-audit"

    adapter = TelegramBusinessBotAdapter(
        bot_token="123:biz",
        connection_store=conn_store,
        resolve_owner_workspace=resolve_ws,
        escalation_bot_username="kifi_escalation_bot",
    )

    # 1. Bot API 9.0+: rights.can_reply=False MUST override deprecated top-level can_reply=True.
    conn_override = SimpleNamespace(
        id="bc-override",
        user=SimpleNamespace(id=10),
        user_chat_id=100,
        is_enabled=True,
        can_reply=True,  # deprecated field says True
        rights=SimpleNamespace(
            can_reply=False,
            can_read_messages=True,
            model_dump=lambda exclude_none=True: {
                "can_reply": False,
                "can_read_messages": True,
            },
        ),
    )
    saved = await adapter.handle_business_connection(conn_override)
    assert saved is not None and saved.can_reply is False

    def _msg(cid: str, *, chat_type: str = "private", sender_id: int = 555):
        return SimpleNamespace(
            business_connection_id=cid,
            from_user=SimpleNamespace(
                id=sender_id, first_name="Client", last_name="", username=None
            ),
            chat=SimpleNamespace(
                id=555,
                type=chat_type,
                first_name="Client",
                last_name="",
                username=None,
            ),
            message_id=42,
            text="Salam",
            date=datetime.now(UTC),
            reply_to_message=None,
        )

    assert await adapter.handle_business_message(_msg("bc-override")) is None

    # 2. rights=None safely falls back to deprecated top-level can_reply.
    conn_legacy = SimpleNamespace(
        id="bc-legacy",
        user=SimpleNamespace(id=11),
        user_chat_id=110,
        is_enabled=True,
        can_reply=True,
        rights=None,
    )
    saved_legacy = await adapter.handle_business_connection(conn_legacy)
    assert saved_legacy is not None and saved_legacy.can_reply is True

    # Non-private chat types and owner echoes MUST be dropped.
    assert (
        await adapter.handle_business_message(_msg("bc-legacy", chat_type="group"))
        is None
    )
    assert (
        await adapter.handle_business_message(_msg("bc-legacy", chat_type="supergroup"))
        is None
    )
    assert (
        await adapter.handle_business_message(_msg("bc-legacy", sender_id=11)) is None
    )

    # 3. Extra sensitive BusinessBotRights trigger warning log without blocking.
    caplog.clear()
    conn_extra = SimpleNamespace(
        id="bc-extra",
        user=SimpleNamespace(id=12),
        user_chat_id=120,
        is_enabled=True,
        can_reply=False,
        rights=SimpleNamespace(
            can_reply=True,
            can_edit_name=True,
            can_transfer_stars=True,
            can_manage_stories=True,
            can_delete_all_messages=True,
            can_transfer_and_upgrade_gifts=True,
            model_dump=lambda exclude_none=True: {
                "can_reply": True,
                "can_edit_name": True,
                "can_transfer_stars": True,
                "can_manage_stories": True,
                "can_delete_all_messages": True,
                "can_transfer_and_upgrade_gifts": True,
            },
        ),
    )
    with caplog.at_level("WARNING", logger="live_adapters.telegram_business"):
        saved_extra = await adapter.handle_business_connection(conn_extra)
    assert saved_extra is not None and saved_extra.can_reply is True
    for perm in (
        "can_edit_name",
        "can_transfer_stars",
        "can_manage_stories",
        "can_delete_all_messages",
        "can_transfer_and_upgrade_gifts",
    ):
        assert perm in caplog.text

    # 4. Outgoing > 4,096 UTF-16 units splits cleanly & always passes business_connection_id.
    long_msg = " ".join(["Salam khoya labas 🔥"] * 300)
    chunks = split_telegram_text(long_msg, MAX_TELEGRAM_MESSAGE_LENGTH)
    assert len(chunks) >= 2
    assert all(
        len(c.encode("utf-16-le")) // 2 <= MAX_TELEGRAM_MESSAGE_LENGTH for c in chunks
    )

    fake_bot = MagicMock()
    fake_bot.send_chat_action = AsyncMock()
    fake_bot.send_message = AsyncMock(
        side_effect=[SimpleNamespace(message_id=100 + i) for i in range(len(chunks))]
    )
    sender = TelegramBusinessSender(
        bot=fake_bot, typing_delay_min_s=0.0, typing_delay_max_s=0.0
    )
    res = await sender.send_reply_parts("ws-audit", "bc-extra", "555", [long_msg])
    assert res.parts_sent == len(chunks)
    assert fake_bot.send_chat_action.await_args.kwargs["business_connection_id"] == (
        "bc-extra"
    )
    for call in fake_bot.send_message.await_args_list:
        assert call.kwargs["business_connection_id"] == "bc-extra"
        assert len(call.kwargs["text"].encode("utf-16-le")) // 2 <= (
            MAX_TELEGRAM_MESSAGE_LENGTH
        )


@pytest.mark.asyncio
async def test_telegram_business_bot_commands_and_startup_contract():
    assert [c.command for c in BUSINESS_BOT_COMMANDS] == ["start", "status", "help"]

    conn_store = InMemoryBusinessConnectionStore()
    linked_requests = []

    async def on_link(req) -> bool:
        linked_requests.append(req)
        return req.token == "valid-tok"

    fake_bot = MagicMock()
    fake_bot.set_my_commands = AsyncMock()
    fake_bot.set_my_description = AsyncMock()
    fake_bot.set_my_short_description = AsyncMock()
    fake_dispatcher = MagicMock()
    fake_dispatcher.include_router = MagicMock()
    fake_dispatcher.start_polling = AsyncMock()
    fake_dispatcher.stop_polling = AsyncMock()

    adapter = TelegramBusinessBotAdapter(
        bot_token="123:biz",
        on_link_account=on_link,
        connection_store=conn_store,
        escalation_bot_username="kifi_escalation_bot",
        bot=fake_bot,
        dispatcher=fake_dispatcher,
    )

    def _cmd_msg(chat_id: int, *, chat_type: str = "private", username: str = "ayoub"):
        msg = SimpleNamespace(
            chat=SimpleNamespace(id=chat_id, type=chat_type),
            from_user=SimpleNamespace(id=chat_id, username=username),
            answer=AsyncMock(),
        )
        return msg

    # /start without token -> clear instructions
    m_plain = _cmd_msg(200)
    await adapter.handle_start(m_plain, CommandObject(prefix="/", command="start"))
    assert "Chat Automation" in m_plain.answer.await_args.args[0]

    # /start with valid & invalid token
    m_ok = _cmd_msg(200)
    await adapter.handle_start(
        m_ok, CommandObject(prefix="/", command="start", args="valid-tok")
    )
    assert "linked" in m_ok.answer.await_args.args[0].lower()
    assert len(linked_requests) == 1 and linked_requests[0].telegram_chat_id == 200

    m_bad = _cmd_msg(200)
    await adapter.handle_start(
        m_bad, CommandObject(prefix="/", command="start", args="expired-tok")
    )
    assert "invalid or expired" in m_bad.answer.await_args.args[0].lower()

    # /status unlinked user
    m_unlinked = _cmd_msg(999)
    await adapter.handle_status(m_unlinked)
    assert "not connected" in m_unlinked.answer.await_args.args[0].lower()

    # /status active with HTML special characters + extra permission warning
    conn_store_record = SimpleNamespace(
        id="bc-<1>&x",
        user=SimpleNamespace(id=200),
        user_chat_id=200,
        is_enabled=True,
        can_reply=True,
        rights=SimpleNamespace(
            can_reply=True,
            can_edit_bio=True,
            model_dump=lambda exclude_none=True: {
                "can_reply": True,
                "can_edit_bio": True,
            },
        ),
    )
    adapter._resolve_owner_workspace = lambda _uid, _cid: asyncio.sleep(
        0, result="ws-200"
    )
    await adapter.handle_business_connection(conn_store_record)
    m_active = _cmd_msg(200)
    await adapter.handle_status(m_active)
    status_text = m_active.answer.await_args.args[0]
    assert "bc-&lt;1&gt;&amp;x" in status_text
    assert "Active" in status_text and "can_edit_bio" in status_text

    # /status disconnected
    conn_store_record.is_enabled = False
    await adapter.handle_business_connection(conn_store_record)
    m_off = _cmd_msg(200)
    await adapter.handle_status(m_off)
    assert "Disconnected" in m_off.answer.await_args.args[0]

    # /help references Chat Automation + separate Escalation Bot handle
    m_help = _cmd_msg(200)
    await adapter.handle_help(m_help)
    help_text = m_help.answer.await_args.args[0]
    assert "Telegram → Settings → Chat Automation" in help_text
    assert "@kifi_escalation_bot" in help_text

    # Non-private chats ignored for commands
    m_grp = _cmd_msg(-1001, chat_type="group")
    await adapter.handle_status(m_grp)
    await adapter.handle_help(m_grp)
    assert m_grp.answer.await_count == 0

    # start_polling registers ONLY exact 3 commands and NEVER touches description/about
    await adapter.start_polling()
    fake_bot.set_my_commands.assert_awaited_once_with(list(BUSINESS_BOT_COMMANDS))
    fake_bot.set_my_description.assert_not_awaited()
    fake_bot.set_my_short_description.assert_not_awaited()
    assert (
        fake_dispatcher.start_polling.await_args.kwargs["allowed_updates"]
        == BUSINESS_ALLOWED_UPDATES
    )


@pytest.mark.asyncio
async def test_three_meta_webhook_challenges_and_per_product_overrides(monkeypatch):
    from live_adapters import config as la_config

    monkeypatch.setattr(
        la_config,
        "settings",
        la_config.LiveAdaptersConfig(
            meta_webhook_verify_token="shared-tok",
            meta_messenger_verify_token="msgr-override",
            meta_instagram_verify_token=None,
            meta_whatsapp_verify_token="wa-override",
        ),
    )
    import live_adapters.meta as meta_mod

    monkeypatch.setattr(meta_mod, "settings", la_config.settings)

    # Messenger uses its override (rejects shared token).
    assert (
        verify_meta_webhook_challenge("messenger", "subscribe", "msgr-override", "ch-m")
        == "ch-m"
    )
    with pytest.raises(WebhookVerificationError):
        verify_meta_webhook_challenge("messenger", "subscribe", "shared-tok", "ch-m")

    # Instagram falls back to shared token.
    assert (
        verify_meta_webhook_challenge("instagram", "subscribe", "shared-tok", "ch-ig")
        == "ch-ig"
    )

    # WhatsApp uses its override.
    assert (
        verify_meta_webhook_challenge("whatsapp", "subscribe", "wa-override", "ch-wa")
        == "ch-wa"
    )

    # Dedicated parsers strictly enforce object type.
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="messenger", account_id="p1", workspace_id="ws", persona_id="pr"
    )
    resolver.register_account(
        platform="instagram", account_id="ig1", workspace_id="ws", persona_id="pr"
    )
    ig_body = {"object": "instagram", "entry": [{"messaging": []}]}
    assert await parse_messenger_webhook_payload(ig_body, resolver) == []
    assert (
        await parse_instagram_webhook_payload({"object": "page", "entry": []}, resolver)
        == []
    )


@pytest.mark.asyncio
async def test_whatsapp_webhook_bsuid_echoes_statuses_and_unmapped():
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="whatsapp",
        account_id="pn-123",
        workspace_id="ws-wa",
        persona_id="p-wa",
    )

    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "smb_message_echoes",
                        "value": {
                            "metadata": {"phone_number_id": "pn-123"},
                            "message_echoes": [
                                {"id": "echo-1", "text": {"body": "my phone reply"}}
                            ],
                        },
                    },
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "+213550000000",
                                "phone_number_id": "pn-123",
                            },
                            "statuses": [
                                {"id": "wamid.s1", "status": "delivered"},
                                {"id": "wamid.s2", "status": "read"},
                            ],
                            "contacts": [
                                {
                                    "profile": {"name": "Karim"},
                                    "wa_id": "213551112233",
                                },
                                {
                                    "profile": {"name": "Jessica"},
                                    "user_id": "US.13491208655302741918",
                                },
                            ],
                            "messages": [
                                {
                                    "from": "213551112233",
                                    "id": "wamid.1",
                                    "timestamp": "1766560000",
                                    "type": "text",
                                    "text": {"body": "Salam via phone!"},
                                },
                                {
                                    # BSUID-only (no "from", no "wa_id")
                                    "from_user_id": "US.13491208655302741918",
                                    "id": "wamid.2",
                                    "timestamp": "1766560010",
                                    "type": "text",
                                    "text": {"body": "Salam via BSUID!"},
                                },
                                {
                                    "from_user_id": "US.13491208655302741918",
                                    "id": "wamid.img",
                                    "timestamp": "1766560020",
                                    "type": "image",
                                    "image": {
                                        "id": "media-1",
                                        "mime_type": "image/jpeg",
                                    },
                                },
                            ],
                        },
                    },
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "unmapped-pn"},
                            "messages": [
                                {
                                    "from": "213559999999",
                                    "id": "wamid.skip",
                                    "timestamp": "1766560030",
                                    "type": "text",
                                    "text": {"body": "skip me"},
                                }
                            ],
                        },
                    },
                ]
            }
        ],
    }

    events = await parse_whatsapp_webhook_payload(payload, resolver)
    assert len(events) == 2
    assert events[0].platform == "whatsapp"
    assert events[0].contact_id == "213551112233"
    assert events[0].raw_metadata["wa_id"] == "213551112233"
    assert events[0].timestamp.tzinfo is UTC

    assert events[1].contact_id == "US.13491208655302741918"
    assert events[1].contact_name == "Jessica"
    assert events[1].raw_metadata["has_bsuid"] is True
    assert "wa_id" not in events[1].raw_metadata

    # Generic dispatcher routes whatsapp_business_account properly too.
    dispatched = await parse_meta_webhook_payload(payload, resolver)
    assert len(dispatched) == 2 and dispatched[0].platform == "whatsapp"


@pytest.mark.asyncio
async def test_whatsapp_cloud_sender_bsuid_4096_split_and_window_error():
    assert is_bsuid("US.13491208655302741918") is True
    assert is_bsuid("213551112233") is False
    assert build_whatsapp_recipient_field("US.13491208655302741918") == {
        "recipient": "US.13491208655302741918"
    }
    assert build_whatsapp_recipient_field("213551112233") == {"to": "213551112233"}

    long_text = " ".join(["Salam"] * 900)
    assert len(long_text) > WHATSAPP_MAX_MESSAGE_LENGTH
    chunks = split_whatsapp_text(long_text, WHATSAPP_MAX_MESSAGE_LENGTH)
    assert len(chunks) >= 2
    assert all(len(c) <= WHATSAPP_MAX_MESSAGE_LENGTH for c in chunks)

    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="whatsapp",
        account_id="pn-123",
        workspace_id="ws-wa",
        persona_id="p-wa",
        outbound_token="tok-wa",
    )

    sent_bodies: list[dict] = []
    sent_urls: list[str] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        sent_urls.append(str(request.url))
        sent_bodies.append(json.loads(request.content))
        return httpx.Response(
            200, json={"messages": [{"id": f"wamid.out.{len(sent_bodies)}"}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        sender = WhatsAppCloudSender(
            account_resolver=resolver,
            graph_api_version="v27.0",
            cloud_api_base_url="https://graph.facebook.com",
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        res = await sender.send_reply_parts(
            "ws-wa", "pn-123", "US.13491208655302741918", [long_text]
        )
    assert res.parts_sent == len(chunks)
    assert all(
        u == "https://graph.facebook.com/v27.0/pn-123/messages" for u in sent_urls
    )
    assert all(
        b.get("recipient") == "US.13491208655302741918" and "to" not in b
        for b in sent_bodies
    )

    # 24-hour customer service window error (code 131047) -> MessagingWindowExpiredError, 0 retries.
    attempts = 0

    def win_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 131047,
                    "message": "Re-engagement message",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(win_handler)) as client:
        sender = WhatsAppCloudSender(
            account_resolver=resolver,
            max_retries=3,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        with pytest.raises(MessagingWindowExpiredError):
            await sender.send_reply_parts("ws-wa", "pn-123", "213551112233", ["Hi"])
    assert attempts == 1

    # Billing error (code 131042) -> PlatformDeliveryError, 0 retries.
    bill_attempts = 0

    def bill_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal bill_attempts
        bill_attempts += 1
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 131042,
                    "message": "Business eligibility payment issue",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(bill_handler)) as client:
        sender = WhatsAppCloudSender(
            account_resolver=resolver,
            max_retries=3,
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=client,
        )
        with pytest.raises(PlatformDeliveryError) as bexc:
            await sender.send_reply_parts("ws-wa", "pn-123", "213551112233", ["Hi"])
    assert bill_attempts == 1 and "Billing Hub" in str(bexc.value)


def test_verify_telegram_business_e2e_imports_and_filters():
    from live_adapters.schemas import BusinessConnectionRecord
    from scripts.verify_telegram_business_e2e import (
        format_mock_reply,
        should_process_business_message,
        summarize_update,
    )

    conn = BusinessConnectionRecord(
        business_connection_id="bc-1",
        workspace_id="ws-1",
        owner_user_id=100,
        user_chat_id=100,
        is_enabled=True,
        can_reply=True,
    )
    echo_msg = SimpleNamespace(
        business_connection_id="bc-1",
        from_user=SimpleNamespace(id=100),
        chat=SimpleNamespace(id=200, type="private"),
        text="my echo",
    )
    ok_msg = SimpleNamespace(
        business_connection_id="bc-1",
        from_user=SimpleNamespace(id=200),
        chat=SimpleNamespace(id=200, type="private"),
        text="Salam!",
    )
    grp_msg = SimpleNamespace(
        business_connection_id="bc-1",
        from_user=SimpleNamespace(id=200),
        chat=SimpleNamespace(id=-100, type="group"),
        text="group",
    )

    assert should_process_business_message(echo_msg, conn) == (False, "owner_echo")
    assert should_process_business_message(grp_msg, conn) == (False, "non_private_chat")
    assert should_process_business_message(ok_msg, conn) == (True, "ok")
    assert "[Kifi E2E Test]" in format_mock_reply("Salam!", "Ahmed")

    fake_upd = SimpleNamespace(
        update_id=1,
        business_connection=None,
        business_message=SimpleNamespace(
            business_connection_id="bc-1",
            chat=SimpleNamespace(
                id=200, first_name="Ahmed", last_name="", username=None
            ),
            from_user=SimpleNamespace(
                id=200, first_name="Ahmed", last_name="", username=None
            ),
            text="Hi there",
        ),
        edited_business_message=None,
        deleted_business_messages=None,
        message=None,
    )
    assert "[INBOUND]" in summarize_update(fake_upd)  # type: ignore[arg-type]


def _make_signed_request(payload: dict, secret: str) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    encoded_payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    encoded_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{encoded_sig}.{encoded_payload}"


def test_meta_signed_request_verification_and_data_deletion_response():
    secret = "meta-secret-123"
    sr = _make_signed_request(
        {
            "algorithm": "HMAC-SHA256",
            "issued_at": 1767360000,
            "user_id": "fb-user-999",
        },
        secret,
    )
    parsed = verify_and_parse_meta_signed_request(sr, secret)
    assert parsed.user_id == "fb-user-999"
    assert parsed.algorithm == "HMAC-SHA256"
    assert parsed.issued_at == 1767360000

    with pytest.raises(WebhookSignatureError):
        verify_and_parse_meta_signed_request(sr, "wrong-secret")
    with pytest.raises(WebhookSignatureError):
        verify_and_parse_meta_signed_request("not-dotted", secret)
    with pytest.raises(WebhookSignatureError):
        verify_and_parse_meta_signed_request(
            _make_signed_request({"algorithm": "SHA1", "user_id": "u1"}, secret),
            secret,
        )
    with pytest.raises(WebhookSignatureError):
        verify_and_parse_meta_signed_request(
            _make_signed_request({"algorithm": "HMAC-SHA256"}, secret),
            secret,
        )

    del_resp = build_meta_data_deletion_response(
        "fb-user-999",
        "https://kifi-dz.vercel.app/data-deletion",
        confirmation_code="kifi_del_abc123",
    )
    assert del_resp.url == "https://kifi-dz.vercel.app/data-deletion?code=kifi_del_abc123"
    assert del_resp.confirmation_code == "kifi_del_abc123"


def test_meta_channel_oauth_urls_and_webhook_redirect_guard():
    # LiveAdaptersConfig blocks /webhooks/meta/* as META_CHANNEL_REDIRECT_URI.
    with pytest.raises(ValueError, match="never reuse /webhooks/meta"):
        LiveAdaptersConfig(
            meta_channel_redirect_uri="https://kifi-backend.vercel.app/webhooks/meta/instagram"
        )

    bad_client = MetaChannelOAuthClient(
        app_id="app-1",
        app_secret="sec-1",
        redirect_uri="https://kifi-backend.vercel.app/webhooks/meta/messenger",
    )
    with pytest.raises(MetaChannelOAuthError, match="never reuse"):
        bad_client.get_authorize_url("messenger", state="csrf-1")

    client = MetaChannelOAuthClient(
        app_id="app-1",
        app_secret="sec-1",
        redirect_uri="https://kifi-dz.vercel.app/channels/meta/callback",
        graph_api_version="v27.0",
        ig_unified_login_config_id="cfg-unified-42",
        whatsapp_embedded_signup_config_id="cfg-wa-99",
    )

    # Messenger Page Login
    msgr_url = urlparse(client.get_authorize_url("messenger", state="st-1"))
    msgr_q = parse_qs(msgr_url.query)
    assert msgr_url.path == "/v27.0/dialog/oauth"
    assert "pages_messaging" in msgr_q["scope"][0]

    # Instagram Unified Login defaults to config_id + override_default_response_type=true
    ig_unified = urlparse(client.get_authorize_url("instagram", state="st-2"))
    ig_uq = parse_qs(ig_unified.query)
    assert ig_uq["config_id"] == ["cfg-unified-42"]
    assert ig_uq["override_default_response_type"] == ["true"]

    # Standalone Instagram Login still works explicitly
    ig_standalone = urlparse(
        client.get_authorize_url("instagram", state="st-3", auth_mode="instagram_login")
    )
    assert ig_standalone.netloc == "www.instagram.com"
    assert "instagram_business_manage_messages" in parse_qs(ig_standalone.query)["scope"][0]

    # WhatsApp uses Embedded Signup config_id when configured, or scopes when omitted
    wa_url = urlparse(client.get_authorize_url("whatsapp", state="st-4"))
    assert parse_qs(wa_url.query)["config_id"] == ["cfg-wa-99"]

    no_cfg_client = MetaChannelOAuthClient(
        app_id="app-1",
        app_secret="sec-1",
        redirect_uri="https://kifi-dz.vercel.app/channels/meta/callback",
    )
    with pytest.raises(MetaChannelOAuthError, match="config_id"):
        no_cfg_client.get_authorize_url("instagram", state="st-5", auth_mode="unified_login")


@pytest.mark.asyncio
async def test_meta_channel_oauth_exchange_discovery_subscribe_and_unified_send():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append((request.method, url))
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)

        # 1. Facebook / Unified / WA OAuth code -> token & long-lived upgrade
        if parsed.netloc == "graph.facebook.com" and parsed.path == "/v27.0/oauth/access_token":
            if qs.get("grant_type") == ["fb_exchange_token"]:
                return httpx.Response(
                    200,
                    json={"access_token": "long-lived-fb-tok", "expires_in": 5184000},
                )
            if qs.get("code") == ["suat-code"]:
                # System-user token has no expiry -> should NOT call fb_exchange_token
                return httpx.Response(
                    200,
                    json={"access_token": "suat-nonexpiring-tok"},
                )
            if qs.get("code") == ["bad-code"]:
                return httpx.Response(
                    400, json={"error": {"code": 100, "message": "Invalid OAuth code"}}
                )
            return httpx.Response(
                200,
                json={"access_token": "short-fb-tok", "expires_in": 3600},
            )

        # 2. Standalone Instagram Login POST code exchange + GET ig_exchange_token
        if parsed.netloc == "api.instagram.com" and parsed.path == "/oauth/access_token":
            return httpx.Response(
                200,
                json={
                    "access_token": "short-ig-tok",
                    "user_id": 1784140011,
                    "permissions": ["instagram_business_manage_messages"],
                },
            )
        if parsed.netloc == "graph.instagram.com" and parsed.path == "/access_token":
            return httpx.Response(
                200,
                json={"access_token": "long-ig-tok", "expires_in": 5184000},
            )

        # 3. /me/accounts (Pages + optional linked IG)
        if parsed.path == "/v27.0/me/accounts":
            if qs.get("access_token") == ["pageless-unified-tok"]:
                return httpx.Response(200, json={"data": []})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "page-101",
                            "name": "Kifi Store DZ",
                            "access_token": "page-tok-101",
                            "tasks": ["MESSAGING", "MANAGE"],
                            "instagram_business_account": {
                                "id": "ig-biz-202",
                                "username": "kifi.store",
                                "name": "Kifi IG",
                            },
                        }
                    ]
                },
            )

        # 4. Page-less Unified Login fallback (/me/instagram_accounts)
        if parsed.path == "/v27.0/me/instagram_accounts":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "ig-direct-303", "username": "direct.ig", "name": "Direct IG"}
                    ]
                },
            )

        # 5. Standalone IG /me
        if parsed.netloc == "graph.instagram.com" and parsed.path == "/v27.0/me":
            return httpx.Response(
                200,
                json={"user_id": "ig-solo-404", "username": "solo.ig", "account_type": "BUSINESS"},
            )

        # 6. WhatsApp /me/businesses + /{waba_id}/phone_numbers
        if parsed.path == "/v27.0/me/businesses":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "biz-1",
                            "owned_whatsapp_business_accounts": {
                                "data": [{"id": "waba-77", "name": "Kifi WABA"}]
                            },
                        }
                    ]
                },
            )
        if parsed.path == "/v27.0/waba-77/phone_numbers":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "pn-555",
                            "display_phone_number": "+213 555 12 34 56",
                            "verified_name": "Kifi Shop",
                            "quality_rating": "GREEN",
                        }
                    ]
                },
            )

        # 7. subscribed_apps + permissions
        if parsed.path.endswith("/subscribed_apps") and request.method == "POST":
            return httpx.Response(200, json={"success": True})
        if parsed.path == "/v27.0/me/permissions":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"permission": "pages_messaging", "status": "granted"},
                        {"permission": "ads_management", "status": "declined"},
                    ]
                },
            )
        return httpx.Response(404, json={"error": {"message": f"Unhandled {url}"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        oauth = MetaChannelOAuthClient(
            app_id="app-1",
            app_secret="sec-1",
            redirect_uri="https://kifi-dz.vercel.app/channels/meta/callback",
            ig_unified_login_config_id="cfg-1",
            client=http,
        )

        # Token exchanges
        fb_tok = await oauth.exchange_code("short-code", platform="messenger")
        assert fb_tok.access_token == "long-lived-fb-tok"
        assert fb_tok.expires_in == 5184000

        suat_tok = await oauth.exchange_code(
            "suat-code", platform="instagram", auth_mode="unified_login"
        )
        assert suat_tok.access_token == "suat-nonexpiring-tok"
        assert suat_tok.expires_in is None

        ig_tok = await oauth.exchange_code(
            "ig-code", platform="instagram", auth_mode="instagram_login"
        )
        assert ig_tok.access_token == "long-ig-tok"
        assert ig_tok.user_id == "1784140011"

        with pytest.raises(MetaChannelOAuthError, match="Invalid OAuth code"):
            await oauth.exchange_code("bad-code", platform="messenger")

        # Asset discovery across Messenger, IG (Unified Page-linked, Unified Page-less, Standalone), WhatsApp
        pages = await oauth.discover_messenger_pages(fb_tok.access_token)
        assert len(pages) == 1
        assert pages[0].account_id == "page-101"
        assert pages[0].access_token == "page-tok-101"

        ig_linked = await oauth.discover_instagram_assets(
            fb_tok.access_token, auth_mode="unified_login"
        )
        assert len(ig_linked) == 1 and ig_linked[0].account_id == "ig-biz-202"
        assert ig_linked[0].auth_mode == "unified_login"

        ig_pageless = await oauth.discover_instagram_assets(
            "pageless-unified-tok", auth_mode="unified_login"
        )
        assert len(ig_pageless) == 1 and ig_pageless[0].account_id == "ig-direct-303"

        ig_solo = await oauth.discover_instagram_assets(
            ig_tok.access_token, auth_mode="instagram_login"
        )
        assert len(ig_solo) == 1 and ig_solo[0].account_id == "ig-solo-404"

        wa_assets = await oauth.discover_whatsapp_assets(fb_tok.access_token)
        assert len(wa_assets) == 1 and wa_assets[0].account_id == "pn-555"
        assert wa_assets[0].waba_id == "waba-77"

        # App webhook subscriptions + permission check
        sub_pg = await oauth.subscribe_app("messenger", "page-101", "page-tok-101")
        assert sub_pg.subscribed is True
        assert sub_pg.subscribed_fields == ["messages", "messaging_handovers"]

        sub_ig = await oauth.subscribe_app(
            "instagram", "ig-biz-202", suat_tok.access_token, auth_mode="unified_login"
        )
        assert sub_ig.subscribed is True

        sub_wa = await oauth.subscribe_app("whatsapp", "waba-77", fb_tok.access_token)
        assert sub_wa.subscribed is True

        assert await oauth.inspect_granted_permissions(fb_tok.access_token) == [
            "pages_messaging"
        ]

    # Store contract + unified_login outbound routing
    conn_store = InMemoryMetaChannelConnectionStore()
    await conn_store.save_channel_asset("ws-1", "persona-1", ig_linked[0])
    listed = await conn_store.list_channel_assets("ws-1", platform="instagram")
    assert len(listed) == 1 and listed[0].account_id == "ig-biz-202"
    assert await conn_store.remove_channel_asset("ws-1", "instagram", "ig-biz-202") is True
    assert await conn_store.list_channel_assets("ws-1") == []

    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="instagram",
        account_id="ig-biz-202",
        workspace_id="ws-1",
        persona_id="persona-1",
        outbound_token="tok-unified",
        meta_auth_mode="unified_login",
    )
    sent_urls: list[str] = []

    def send_handler(request: httpx.Request) -> httpx.Response:
        sent_urls.append(str(request.url))
        return httpx.Response(200, json={"message_id": "m-unified-1"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send_handler)) as send_http:
        sender = MetaGraphSender(
            platform="instagram",
            account_resolver=resolver,
            graph_api_version="v27.0",
            typing_delay_min_s=0.0,
            typing_delay_max_s=0.0,
            client=send_http,
        )
        res = await sender.send_reply_parts("ws-1", "ig-biz-202", "u-1", ["Salam khoya!"])
    assert res.status == "sent"
    assert all(
        u == "https://graph.facebook.com/v27.0/ig-biz-202/messages" for u in sent_urls
    )
