"""Integration and unit tests for FastAPI webhook routes and DB runtime stores."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import get_settings
from app.main import create_app
from app.services.security import encrypt_secret
from app.services.state_store import InMemoryStateStore
from app.services.webhook_runtime import (
    DbAccountResolver,
    DbAutoReplyControlStore,
    DbBusinessConnectionStore,
    DbConversationHistoryProvider,
    DbEscalationStateStore,
    DbTelegramChatIdProvider,
    DbTelegramLinkHandler,
    DbTelegramUpdateDedupStore,
    DbWebhookDeduplicationStore,
    build_webhook_runtime,
)
from db.models import (
    Account,
    AuthProvider,
    ContactAutoReplySetting,
    Escalation,
    Message,
    Persona,
    PersonaStatus,
    ProcessedTelegramUpdate,
    ProcessedWebhookEvent,
    SocialConnection,
    SocialConnectionStatus,
    SocialProvider,
    SourcePlatform,
    TelegramLinkToken,
    User,
)
from live_adapters import BusinessConnectionRecord, EscalationContext
from live_adapters.config import LiveAdaptersConfig
from rag_bridge import DoneEvent, MessagePartEvent, RAGWebSocketBridge
from telegram_bot import (
    AccountLinkRequest,
    AutoReplyDecision,
    ContactKey,
    EscalationActionResult,
    EscalationRecord,
    InvalidLinkTokenError,
    TelegramWebhookAuthError,
)
from telegram_bot.webhook import SECRET_TOKEN_HEADER


def _sign_meta(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class _FakeRAGBridge:
    async def stream_inference(self, req, timeout: float = 30.0):
        yield MessagePartEvent(request_id=req.request_id, text="Salam!", part_index=0)
        yield DoneEvent(request_id=req.request_id, tokens_used=12, confidence=0.95)


async def _seed_user_and_persona(
    session_factory,
    *,
    email: str | None = None,
    telegram_chat_id: int | None = None,
    persona_status: PersonaStatus = PersonaStatus.ready,
    persona_active: bool = True,
) -> tuple[User, Persona]:
    async with session_factory() as session:
        user = User(
            auth_provider=AuthProvider.local,
            email=email or f"wh-{uuid.uuid4().hex[:8]}@example.com",
            telegram_chat_id=telegram_chat_id,
        )
        session.add(user)
        await session.flush()
        persona = Persona(
            user_id=user.id,
            name=f"Persona-{uuid.uuid4().hex[:6]}",
            status=persona_status,
            is_active=persona_active,
        )
        session.add(persona)
        await session.commit()
        await session.refresh(user)
        await session.refresh(persona)
        return user, persona


@pytest.mark.asyncio
async def test_meta_webhook_get_challenge_and_bad_token(api_ctx, monkeypatch):
    client = api_ctx["client"]
    from live_adapters import meta as live_meta

    monkeypatch.setattr(
        live_meta,
        "settings",
        LiveAdaptersConfig(
            meta_webhook_verify_token="shared-verify-tok",
            meta_messenger_verify_token="msgr-verify-tok",
            meta_instagram_verify_token=None,
            meta_whatsapp_verify_token="wa-verify-tok",
        ),
    )

    # Messenger (override token)
    ok_msgr = await client.get(
        "/webhooks/meta/messenger",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "msgr-verify-tok",
            "hub.challenge": "ch-msgr-123",
        },
    )
    assert ok_msgr.status_code == 200
    assert ok_msgr.text == "ch-msgr-123"
    assert ok_msgr.headers["content-type"].startswith("text/plain")

    # Instagram (falls back to shared token)
    ok_ig = await client.get(
        "/webhooks/meta/instagram",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "shared-verify-tok",
            "hub.challenge": "ch-ig-456",
        },
    )
    assert ok_ig.status_code == 200
    assert ok_ig.text == "ch-ig-456"

    # WhatsApp (override token)
    ok_wa = await client.get(
        "/webhooks/meta/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wa-verify-tok",
            "hub.challenge": "ch-wa-789",
        },
    )
    assert ok_wa.status_code == 200
    assert ok_wa.text == "ch-wa-789"

    # Invalid verify token or mode rejected with 403 across all platforms.
    for platform in ("messenger", "instagram", "whatsapp"):
        bad_tok = await client.get(
            f"/webhooks/meta/{platform}",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": "ch",
            },
        )
        assert bad_tok.status_code == 403

        bad_mode = await client.get(
            f"/webhooks/meta/{platform}",
            params={
                "hub.mode": "unsubscribe",
                "hub.verify_token": "shared-verify-tok",
                "hub.challenge": "ch",
            },
        )
        assert bad_mode.status_code == 403


@pytest.mark.asyncio
async def test_meta_webhook_post_signature_and_dispatch_all_platforms(
    api_ctx, monkeypatch
):
    client = api_ctx["client"]
    app = api_ctx["app"]
    session_factory = api_ctx["session_factory"]
    secret = "meta-app-secret"  # matches conftest test_env

    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BUSINESS_BOT_TOKEN", raising=False)

    user, persona = await _seed_user_and_persona(session_factory)
    async with session_factory() as session:
        session.add_all(
            [
                Account(
                    persona_id=persona.id,
                    source=SourcePlatform.facebook,
                    acc_name="page-100",
                ),
                Account(
                    persona_id=persona.id,
                    source=SourcePlatform.instagram,
                    acc_name="ig-200",
                ),
                Account(
                    persona_id=persona.id,
                    source=SourcePlatform.whatsapp,
                    acc_name="wa-pn-300",
                ),
            ]
        )
        await session.commit()

    runtime = build_webhook_runtime(session_factory, _FakeRAGBridge(), get_settings())
    dispatched = []

    async def spy_process(events):
        dispatched.extend(events)

    runtime.process_meta_events = AsyncMock(side_effect=spy_process)
    app.state.webhook_runtime = runtime

    try:
        # 1. Missing or bad X-Hub-Signature-256 -> 403; invalid JSON -> 400.
        raw_bad_sig = json.dumps({"object": "page", "entry": []}).encode("utf-8")
        for platform in ("messenger", "instagram", "whatsapp"):
            no_sig = await client.post(
                f"/webhooks/meta/{platform}", content=raw_bad_sig
            )
            assert no_sig.status_code == 403

            bad_sig = await client.post(
                f"/webhooks/meta/{platform}",
                content=raw_bad_sig,
                headers={"X-Hub-Signature-256": "sha256=" + ("0" * 64)},
            )
            assert bad_sig.status_code == 403

        invalid_json = b"{not-json"
        bad_json_resp = await client.post(
            "/webhooks/meta/messenger",
            content=invalid_json,
            headers={"X-Hub-Signature-256": _sign_meta(invalid_json, secret)},
        )
        assert bad_json_resp.status_code == 400

        # 2. Valid Messenger payload
        msgr_body = json.dumps(
            {
                "object": "page",
                "entry": [
                    {
                        "messaging": [
                            {
                                "sender": {"id": "psid-msgr-1", "name": "Karim"},
                                "recipient": {"id": "page-100"},
                                "timestamp": 1735800000000,
                                "message": {"mid": "m-msgr-1", "text": "Salam page"},
                            }
                        ]
                    }
                ],
            }
        ).encode("utf-8")
        msgr_resp = await client.post(
            "/webhooks/meta/messenger",
            content=msgr_body,
            headers={
                "X-Hub-Signature-256": _sign_meta(msgr_body, secret),
                "Content-Type": "application/json",
            },
        )
        assert msgr_resp.status_code == 200
        assert msgr_resp.json() == {"status": "ok", "events_queued": 1}

        # 3. Valid Instagram payload
        ig_body = json.dumps(
            {
                "object": "instagram",
                "entry": [
                    {
                        "messaging": [
                            {
                                "sender": {"id": "ig-u-1", "username": "ahmed.ig"},
                                "recipient": {"id": "ig-200"},
                                "timestamp": 1735800010000,
                                "message": {"mid": "m-ig-1", "text": "Wach rak"},
                            }
                        ]
                    }
                ],
            }
        ).encode("utf-8")
        ig_resp = await client.post(
            "/webhooks/meta/instagram",
            content=ig_body,
            headers={
                "X-Hub-Signature-256": _sign_meta(ig_body, secret),
                "Content-Type": "application/json",
            },
        )
        assert ig_resp.status_code == 200
        assert ig_resp.json() == {"status": "ok", "events_queued": 1}

        # 4. Valid WhatsApp payload (BSUID + ignored smb_message_echoes)
        wa_body = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "changes": [
                            {
                                "field": "smb_message_echoes",
                                "value": {"metadata": {"phone_number_id": "wa-pn-300"}},
                            },
                            {
                                "field": "messages",
                                "value": {
                                    "metadata": {"phone_number_id": "wa-pn-300"},
                                    "contacts": [
                                        {
                                            "user_id": "US.13491208655302741918",
                                            "profile": {"name": "Yasmine"},
                                        }
                                    ],
                                    "messages": [
                                        {
                                            "from_user_id": "US.13491208655302741918",
                                            "id": "wamid.1",
                                            "timestamp": "1735800020",
                                            "type": "text",
                                            "text": {"body": "Salam WA"},
                                        }
                                    ],
                                },
                            },
                        ]
                    }
                ],
            }
        ).encode("utf-8")
        wa_resp = await client.post(
            "/webhooks/meta/whatsapp",
            content=wa_body,
            headers={
                "X-Hub-Signature-256": _sign_meta(wa_body, secret),
                "Content-Type": "application/json",
            },
        )
        assert wa_resp.status_code == 200
        assert wa_resp.json() == {"status": "ok", "events_queued": 1}

        assert runtime.process_meta_events.await_count == 3
        assert len(dispatched) == 3
        assert [ev.platform for ev in dispatched] == [
            "messenger",
            "instagram",
            "whatsapp",
        ]
        assert all(ev.workspace_id == str(user.id) for ev in dispatched)
        assert dispatched[2].contact_id == "US.13491208655302741918"
        assert dispatched[2].contact_name == "Yasmine"
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_telegram_escalation_and_business_webhook_routes(api_ctx, monkeypatch):
    client = api_ctx["client"]
    app = api_ctx["app"]
    session_factory = api_ctx["session_factory"]

    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_BUSINESS_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", raising=False)

    # 1. Unconfigured handlers return 503.
    sample_update = {"update_id": 100}
    esc_503 = await client.post("/webhooks/telegram/escalation", json=sample_update)
    assert esc_503.status_code == 503
    biz_503 = await client.post("/webhooks/telegram/business", json=sample_update)
    assert biz_503.status_code == 503

    # 2. Invalid JSON or non-object payload returns 400.
    bad_json = await client.post(
        "/webhooks/telegram/escalation",
        content=b"{bad",
        headers={"Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400
    non_obj = await client.post("/webhooks/telegram/business", json=[1, 2, 3])
    assert non_obj.status_code == 400

    # 3. Configured fake handlers verify secret header (403), processed, duplicate, bad update (400).
    class _FakeTelegramHandler:
        def __init__(self, expected_secret: str) -> None:
            self.expected_secret = expected_secret
            self.seen: set[int] = set()

        async def handle_raw_update(self, secret_header: str | None, payload: dict):
            if secret_header != self.expected_secret:
                raise TelegramWebhookAuthError("Invalid secret header")
            uid = payload.get("update_id")
            if isinstance(uid, bool) or not isinstance(uid, int):
                raise TypeError("Missing integer update_id")
            if uid in self.seen:
                return "duplicate"
            self.seen.add(uid)
            return "processed"

        async def close(self) -> None:
            return None

    runtime = build_webhook_runtime(session_factory, _FakeRAGBridge(), get_settings())
    runtime.escalation_handler = _FakeTelegramHandler("esc-secret-1")  # type: ignore[assignment]
    runtime.business_handler = _FakeTelegramHandler("biz-secret-2")  # type: ignore[assignment]
    app.state.webhook_runtime = runtime

    try:
        for path, secret in (
            ("/webhooks/telegram/escalation", "esc-secret-1"),
            ("/webhooks/telegram/business", "biz-secret-2"),
        ):
            bad_auth = await client.post(
                path,
                json={"update_id": 1},
                headers={SECRET_TOKEN_HEADER: "wrong"},
            )
            assert bad_auth.status_code == 403

            missing_uid = await client.post(
                path,
                json={"message": {}},
                headers={SECRET_TOKEN_HEADER: secret},
            )
            assert missing_uid.status_code == 400

            first = await client.post(
                path,
                json={"update_id": 42},
                headers={SECRET_TOKEN_HEADER: secret},
            )
            assert first.status_code == 200
            assert first.json() == {"status": "processed"}

            dup = await client.post(
                path,
                json={"update_id": 42},
                headers={SECRET_TOKEN_HEADER: secret},
            )
            assert dup.status_code == 200
            assert dup.json() == {"status": "duplicate"}
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_db_auto_reply_control_store_and_uuid_resilience(api_ctx):
    sf = api_ctx["session_factory"]
    store = DbAutoReplyControlStore(sf)

    user, _ = await _seed_user_and_persona(sf, telegram_chat_id=987654)
    ws = str(user.id)

    assert await store.resolve_workspace_by_chat_id(987654) == ws
    assert await store.resolve_workspace_by_chat_id(111111) is None

    # Malformed workspace_id fails closed gracefully without crashing.
    bad_key = ContactKey(
        workspace_id="not-a-uuid", platform="instagram", contact_id="c-1"
    )
    bad_dec = await store.can_auto_reply(bad_key)
    assert bad_dec.allowed is False
    bad_ov = await store.get_overview("not-a-uuid")
    assert bad_ov.workspace_id == "not-a-uuid"
    assert bad_ov.contacts == []
    await store.set_global_paused("not-a-uuid", True)
    await store.set_platform_paused("not-a-uuid", "instagram", True)

    ig_ahmed = ContactKey(workspace_id=ws, platform="instagram", contact_id="ig-ahmed")
    tg_ahmed = ContactKey(workspace_id=ws, platform="telegram", contact_id="tg-ahmed")
    await store.upsert_contact_metadata(
        workspace_id=ws,
        platform="instagram",
        contact_id="ig-ahmed",
        display_name="Ahmed",
        handle="@ahmed.ig",
    )
    await store.upsert_contact_metadata(
        workspace_id=ws,
        platform="telegram",
        contact_id="tg-ahmed",
        display_name="Ahmed",
        handle="@ahmed_tg",
    )

    assert (await store.can_auto_reply(ig_ahmed)).allowed is True
    assert (await store.can_auto_reply(tg_ahmed)).allowed is True

    # Contact-level toggle isolates IG Ahmed from TG Ahmed.
    await store.set_contact_status(ig_ahmed, "paused_manual")
    ig_dec = await store.can_auto_reply(ig_ahmed)
    tg_dec = await store.can_auto_reply(tg_ahmed)
    assert not ig_dec.allowed and ig_dec.reason == "contact_paused_manual"
    assert tg_dec.allowed

    # Platform toggle pauses Telegram without erasing IG Ahmed's paused_manual.
    await store.set_platform_paused(ws, "telegram", True)
    tg_plat_dec = await store.can_auto_reply(tg_ahmed)
    assert not tg_plat_dec.allowed and tg_plat_dec.reason == "platform_paused"

    # Global toggle overrides everything non-destructively, then resumes cleanly.
    await store.set_global_paused(ws, True)
    glob_dec = await store.can_auto_reply(tg_ahmed)
    assert not glob_dec.allowed and glob_dec.reason == "global_paused"
    await store.set_global_paused(ws, False)

    # Telegram platform stays paused; IG Ahmed stays paused_manual.
    assert (await store.can_auto_reply(tg_ahmed)).reason == "platform_paused"
    assert (await store.can_auto_reply(ig_ahmed)).reason == "contact_paused_manual"

    await store.set_platform_paused(ws, "telegram", False)
    assert (await store.can_auto_reply(tg_ahmed)).allowed is True

    # Verify paused_until expiry behavior.
    now = datetime.now(UTC)
    async with sf() as session:
        row = await session.get(
            ContactAutoReplySetting, (user.id, "telegram", "tg-ahmed")
        )
        assert row is not None
        row.status = "paused_until"
        row.paused_until = now + timedelta(minutes=15)
        await session.commit()
    assert (
        await store.can_auto_reply(tg_ahmed, now=now)
    ).reason == "contact_paused_until"
    assert (
        await store.can_auto_reply(tg_ahmed, now=now + timedelta(minutes=20))
    ).allowed is True

    ov = await store.get_overview(ws)
    assert ov.global_paused is False
    assert ov.platform_paused["telegram"] is False
    assert len(ov.contacts) == 2


@pytest.mark.asyncio
async def test_db_telegram_link_handler_valid_expired_and_used(api_ctx):
    sf = api_ctx["session_factory"]
    handler = DbTelegramLinkHandler(sf)
    user, _ = await _seed_user_and_persona(sf)

    raw_valid = "valid-deep-link-token-123"
    raw_expired = "expired-deep-link-token-456"
    now = datetime.now(UTC)

    async with sf() as session:
        session.add_all(
            [
                TelegramLinkToken(
                    token=hashlib.sha256(raw_valid.encode()).hexdigest(),
                    user_id=user.id,
                    expires_at=now + timedelta(minutes=10),
                ),
                TelegramLinkToken(
                    token=hashlib.sha256(raw_expired.encode()).hexdigest(),
                    user_id=user.id,
                    expires_at=now - timedelta(minutes=1),
                ),
            ]
        )
        await session.commit()

    # Missing token raises InvalidLinkTokenError.
    with pytest.raises(InvalidLinkTokenError):
        await handler(
            AccountLinkRequest(
                token="unknown-token",
                telegram_chat_id=555001,
                telegram_username="ayoub",
            )
        )

    # Expired token raises InvalidLinkTokenError.
    with pytest.raises(InvalidLinkTokenError):
        await handler(
            AccountLinkRequest(
                token=raw_expired,
                telegram_chat_id=555001,
                telegram_username="ayoub",
            )
        )

    # Valid token binds chat_id and username and marks token used.
    ok = await handler(
        AccountLinkRequest(
            token=raw_valid,
            telegram_chat_id=555001,
            telegram_username="@ayoub_dz",
        )
    )
    assert ok is True

    async with sf() as session:
        refreshed_user = await session.get(User, user.id)
        assert refreshed_user is not None
        assert refreshed_user.telegram_chat_id == 555001
        assert refreshed_user.telegram_username == "ayoub_dz"
        tok_row = await session.get(
            TelegramLinkToken, hashlib.sha256(raw_valid.encode()).hexdigest()
        )
        assert tok_row is not None and tok_row.used_at is not None

    # Replay of already-used token fails closed.
    with pytest.raises(InvalidLinkTokenError):
        await handler(
            AccountLinkRequest(
                token=raw_valid,
                telegram_chat_id=555001,
                telegram_username="ayoub_dz",
            )
        )


@pytest.mark.asyncio
async def test_db_dedup_stores_atomic_insert_and_ttl_cleanup(api_ctx):
    sf = api_ctx["session_factory"]
    tg_dedup = DbTelegramUpdateDedupStore(sf, ttl_seconds=60.0)
    wh_dedup = DbWebhookDeduplicationStore(sf, ttl_seconds=60.0)

    assert await tg_dedup.mark_seen_if_new("escalation", 101) is True
    assert await tg_dedup.mark_seen_if_new("escalation", 101) is False
    # Different bot_name with same update_id is distinct.
    assert await tg_dedup.mark_seen_if_new("business", 101) is True

    assert await wh_dedup.mark_seen_if_new("whatsapp", "pn-1", "msg-1") is True
    assert await wh_dedup.mark_seen_if_new("whatsapp", "pn-1", "msg-1") is False
    assert await wh_dedup.mark_seen_if_new("instagram", "ig-1", "msg-1") is True

    # Pre-inserted expired rows are cleaned up and allowed again.
    past = datetime.now(UTC) - timedelta(seconds=10)
    async with sf() as session:
        session.add(
            ProcessedTelegramUpdate(
                bot_name="escalation", update_id=999, expires_at=past
            )
        )
        session.add(
            ProcessedWebhookEvent(
                platform="messenger",
                account_id="p-1",
                message_id="mid-expired",
                expires_at=past,
            )
        )
        await session.commit()

    assert await tg_dedup.mark_seen_if_new("escalation", 999) is True
    assert await wh_dedup.mark_seen_if_new("messenger", "p-1", "mid-expired") is True


@pytest.mark.asyncio
async def test_db_business_connection_escalation_history_chat_id_and_resolver(
    api_ctx, monkeypatch
):
    sf = api_ctx["session_factory"]
    fernet_key = api_ctx["fernet_key"]

    user, persona = await _seed_user_and_persona(sf, telegram_chat_id=777001)
    ws = str(user.id)

    biz_store = DbBusinessConnectionStore(sf)
    esc_store = DbEscalationStateStore(sf)
    history_provider = DbConversationHistoryProvider(sf)
    chat_id_provider = DbTelegramChatIdProvider(sf)
    resolver = DbAccountResolver(sf, encryption_key=fernet_key)

    # 1. TelegramChatIdProvider
    assert await chat_id_provider.get_linked_chat_id(ws) == 777001
    assert await chat_id_provider.get_linked_chat_id("bad-uuid") is None

    # 2. BusinessConnectionStore
    rec = BusinessConnectionRecord(
        business_connection_id="bc-10",
        workspace_id=ws,
        owner_user_id=777001,
        user_chat_id=777001,
        is_enabled=True,
        can_reply=True,
        rights={"can_reply": True, "can_read_messages": True},
    )
    await biz_store.upsert_connection(rec)
    fetched = await biz_store.get_connection("bc-10")
    assert fetched is not None
    assert fetched.can_reply is True
    by_chat = await biz_store.get_connection_by_user_chat_id(777001)
    assert by_chat is not None and by_chat.business_connection_id == "bc-10"
    assert await biz_store.resolve_owner_workspace(777001, 777001) == ws

    # 3. AccountResolver: telegram via BusinessConnection & Account fallback
    assert await resolver.resolve_account("telegram", "bc-10") == (ws, str(persona.id))
    await biz_store.upsert_connection(rec.model_copy(update={"is_enabled": False}))
    assert await resolver.resolve_account("telegram", "bc-10") is None

    async with sf() as session:
        wa_acc = Account(
            persona_id=persona.id,
            source=SourcePlatform.whatsapp,
            acc_name="wa-pn-55",
        )
        tg_acc = Account(
            persona_id=persona.id,
            source=SourcePlatform.telegram,
            acc_name="tg-fallback-acc",
        )
        msgr_acc = Account(
            persona_id=persona.id,
            source=SourcePlatform.facebook,
            acc_name="fb-page-77",
        )
        session.add_all([wa_acc, tg_acc, msgr_acc])
        await session.flush()

        now = datetime.now(UTC)
        session.add_all(
            [
                Message(
                    acc_id=msgr_acc.acc_id,
                    conversation_id="contact-9",
                    sender_name="Client",
                    is_from_user=False,
                    message="Salam",
                    sent_at=now - timedelta(minutes=3),
                ),
                Message(
                    acc_id=msgr_acc.acc_id,
                    conversation_id="contact-9",
                    sender_name="Owner",
                    is_from_user=True,
                    message="Ahla!",
                    sent_at=now - timedelta(minutes=2),
                ),
                Message(
                    acc_id=msgr_acc.acc_id,
                    conversation_id="contact-9",
                    sender_name="Client",
                    is_from_user=False,
                    message="Bghit nse9sik",
                    sent_at=now - timedelta(minutes=1),
                ),
            ]
        )
        # Active SocialConnection for Telegram MTProto token decryption
        session.add(
            SocialConnection(
                user_id=user.id,
                provider=SocialProvider.telegram,
                external_user_id="777001",
                encrypted_access_token=encrypt_secret("secret-tg-token", fernet_key),
                status=SocialConnectionStatus.active,
            )
        )
        await session.commit()
        wa_acc_id = str(wa_acc.acc_id)

    assert await resolver.resolve_account("telegram", "tg-fallback-acc") == (
        ws,
        str(persona.id),
    )
    assert await resolver.resolve_account("whatsapp", "wa-pn-55") == (
        ws,
        str(persona.id),
    )
    assert await resolver.resolve_account("whatsapp", wa_acc_id) == (
        ws,
        str(persona.id),
    )
    assert await resolver.resolve_account("messenger", "fb-page-77") == (
        ws,
        str(persona.id),
    )

    assert await resolver.get_outbound_token(ws, "telegram", "tg-fallback-acc") == (
        "secret-tg-token"
    )

    monkeypatch.setenv("WHATSAPP_TEST_PHONE_NUMBER_ID", "wa-pn-55")
    monkeypatch.setenv("WHATSAPP_TEST_ACCESS_TOKEN", "wa-env-token-xyz")
    assert await resolver.get_outbound_token(ws, "whatsapp", "wa-pn-55") == (
        "wa-env-token-xyz"
    )

    # Wrong key fails closed without raising.
    bad_resolver = DbAccountResolver(
        sf, encryption_key=Fernet.generate_key().decode("utf-8")
    )
    assert (
        await bad_resolver.get_outbound_token(ws, "telegram", "tg-fallback-acc") is None
    )

    # Meta auth mode detects unified_login when Meta providers exist in DB.
    async with sf() as session:
        session.add(
            SocialConnection(
                user_id=user.id,
                provider=SocialProvider.telegram,
                external_user_id="meta-ig-unified-1",
                granted_scope=json.dumps({"meta_auth_mode": "unified_login"}),
                status=SocialConnectionStatus.active,
            )
        )
        await session.commit()
    assert (
        await resolver.get_meta_auth_mode(ws, "instagram", "ig-default")
        == "instagram_login"
    )
    assert (
        await resolver.get_meta_auth_mode(ws, "messenger", "fb-page-77")
        == "facebook_page"
    )
    monkeypatch.setattr(
        "app.services.webhook_runtime._meta_social_providers",
        lambda _plat: [SocialProvider.telegram],
    )
    assert (
        await resolver.get_meta_auth_mode(ws, "instagram", "meta-ig-unified-1")
        == "unified_login"
    )

    # 4. ConversationHistoryProvider returns latest N ordered chronologically (oldest->newest).
    turns = await history_provider.get_recent_history(
        ContactKey(workspace_id=ws, platform="messenger", contact_id="contact-9"),
        limit=2,
    )
    assert [t["text"] for t in turns] == ["Ahla!", "Bghit nse9sik"]
    assert all(datetime.fromisoformat(t["timestamp"]).tzinfo is not None for t in turns)

    # 5. DbEscalationStateStore save/get/update + context round-trip.
    esc_id = str(uuid.uuid4())
    ctx = EscalationContext(
        escalation_id=esc_id,
        workspace_id=ws,
        platform="messenger",
        account_id="fb-page-77",
        contact_id="contact-9",
        suggested_draft="Draft reply",
    )
    await esc_store.save_context(ctx)
    loaded_ctx = await esc_store.get_context(esc_id)
    assert loaded_ctx == ctx

    esc_rec = EscalationRecord(
        escalation_id=esc_id,
        workspace_id=ws,
        platform="messenger",
        contact_id="contact-9",
        contact_name="Client",
        owner_chat_id=777001,
        alert_chat_id=777001,
        alert_message_id=321,
        alert_html_text="<b>Alert</b>",
        status="pending",
    )
    await esc_store.save(esc_rec)
    got_esc = await esc_store.get(esc_id)
    assert got_esc is not None
    assert got_esc.alert_message_id == 321

    got_esc.status = "resolved"
    got_esc.resolved_action = "approve"
    await esc_store.update(got_esc)
    async with sf() as session:
        db_esc = await session.get(Escalation, uuid.UUID(esc_id))
        assert db_esc is not None
        assert db_esc.status == "resolved"
        assert db_esc.resolved_action == "approve"
        assert db_esc.resolved_at is not None


@pytest.mark.asyncio
async def test_webhook_runtime_lifespan_and_escalation_callbacks(api_ctx, monkeypatch):
    sf = api_ctx["session_factory"]
    user, _ = await _seed_user_and_persona(sf, telegram_chat_id=888001)
    ws = str(user.id)

    # 1. Lifespan with missing bot tokens builds runtime cleanly with None handlers.
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_BUSINESS_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("RAG_WS_API_KEY", "")

    store = InMemoryStateStore()
    app = create_app(
        state_store=store,
        rag_bridge=RAGWebSocketBridge(
            ws_url="ws://localhost:8001/ws/inference", api_key=""
        ),
    )
    app.state.session_factory = sf

    async with app.router.lifespan_context(app):
        runtime = app.state.webhook_runtime
        assert runtime is not None
        assert runtime.escalation_handler is None
        assert runtime.business_handler is None

        # Wire fake sender & test escalation context + action + auto-reply decision.
        sent_calls: list[tuple[str, str, str, list[str]]] = []

        class _SpySender:
            async def send_reply_parts(
                self,
                workspace_id: str,
                account_id: str,
                contact_id: str,
                parts: list[str],
            ):
                sent_calls.append((workspace_id, account_id, contact_id, parts))
                return SimpleNamespace(
                    platform="messenger",
                    account_id=account_id,
                    contact_id=contact_id,
                    sent_message_ids=["m-1"],
                    parts_sent=len(parts),
                    status="sent",
                    error=None,
                )

        runtime.sender_registry.register("messenger", _SpySender())

        esc_id = str(uuid.uuid4())
        await runtime.on_escalation_created(
            EscalationContext(
                escalation_id=esc_id,
                workspace_id=ws,
                platform="messenger",
                account_id="fb-page-1",
                contact_id="c-42",
                suggested_draft="Salam approved draft!",
            )
        )
        await runtime.on_escalation_action(
            EscalationActionResult(
                escalation_id=esc_id,
                action="approve",
                acted_by_chat_id=888001,
            )
        )
        assert sent_calls == [(ws, "fb-page-1", "c-42", ["Salam approved draft!"])]

        await runtime.on_auto_reply_decision(
            AutoReplyDecision(
                escalation_id=esc_id,
                workspace_id=ws,
                platform="messenger",
                contact_id="c-42",
                keep_auto_reply=False,
                acted_by_chat_id=888001,
            )
        )
        async with sf() as session:
            c_row = await session.scalar(
                select(ContactAutoReplySetting).where(
                    ContactAutoReplySetting.workspace_id == user.id,
                    ContactAutoReplySetting.platform == "messenger",
                    ContactAutoReplySetting.contact_id == "c-42",
                )
            )
            assert c_row is not None and c_row.status == "paused_manual"

    # 2. Valid Telegram bot tokens + secrets build both TelegramWebhookHandlers.
    monkeypatch.setenv(
        "TELEGRAM_BOT_TOKEN", "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
    )
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "esc_secret_abc123")
    monkeypatch.setenv(
        "TELEGRAM_BUSINESS_BOT_TOKEN",
        "654321:XYZ-DEF1234ghIkl-zyx57W2v1u123ew11",
    )
    monkeypatch.setenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", "biz_secret_xyz456")

    runtime2 = build_webhook_runtime(sf, _FakeRAGBridge(), get_settings())
    try:
        assert runtime2.escalation_handler is not None
        assert runtime2.business_handler is not None
    finally:
        await runtime2.close()
