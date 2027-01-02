"""Tests for serverless Telegram webhooks, Redis burst coalescing, FSM, and bot-link API."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from sqlalchemy import select

from app.main import create_app
from app.services.state_store import InMemoryStateStore
from app.services.webhook_runtime import build_webhook_runtime
from db.models import (
    BusinessConnection,
    Persona,
    PersonaStatus,
    TelegramLinkToken,
    User,
)
from live_adapters.interfaces import ServerlessDebouncer
from live_adapters.schemas import IncomingMessageEvent
from rag_bridge import DoneEvent, MessagePartEvent
from telegram_bot.storage import create_bot_fsm_storage, resolve_reachable_fsm_storage
from telegram_bot.webhook import SECRET_TOKEN_HEADER


class _FakeAsyncRedis:
    """Minimal async Redis test double supporting lists, string keys, and ping."""

    def __init__(self, *, fail_write: bool = False) -> None:
        self._strings: dict[str, bytes] = {}
        self._lists: dict[str, list[bytes]] = {}
        self.fail_write = fail_write
        self.closed = False

    async def rpush(self, key: str, value: str) -> int:
        if self.fail_write:
            raise OSError("Redis write unavailable")
        bucket = self._lists.setdefault(key, [])
        bucket.append(value.encode("utf-8"))
        return len(bucket)

    async def expire(self, _key: str, _ttl: int) -> bool:
        return True

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        _ = ex
        self._strings[key] = value.encode("utf-8")
        return True

    async def llen(self, key: str) -> int:
        return len(self._lists.get(key, []))

    async def get(self, key: str) -> bytes | None:
        return self._strings.get(key)

    async def lrange(self, key: str, start: int, end: int) -> list[bytes]:
        items = self._lists.get(key, [])
        if end == -1:
            return items[start:]
        return items[start : end + 1]

    async def delete(self, *keys: str) -> int:
        count = 0
        for key in keys:
            if key in self._strings:
                del self._strings[key]
                count += 1
            if key in self._lists:
                del self._lists[key]
                count += 1
        return count

    async def aclose(self) -> None:
        self.closed = True


class _FakeRAGBridge:
    def __init__(self, reply_text: str = "Salam khoya, labas!"):
        self.reply_text = reply_text
        self.requests = []

    async def stream_inference(self, req, timeout: float = 30.0):
        self.requests.append(req)
        yield MessagePartEvent(
            request_id=req.request_id, text=self.reply_text, part_index=0
        )
        yield DoneEvent(request_id=req.request_id, tokens_used=18, confidence=0.96)


@pytest.mark.asyncio
async def test_bot_fsm_storage_selects_redis_and_falls_back_cleanly():
    assert isinstance(create_bot_fsm_storage(""), MemoryStorage)
    assert isinstance(
        create_bot_fsm_storage("redis://localhost:6379/0", use_in_memory=True),
        MemoryStorage,
    )

    redis_storage = create_bot_fsm_storage("rediss://default:secret@redis.example:6379/0")
    assert isinstance(redis_storage, RedisStorage)
    # Swap underlying client ping to fail so fallback to MemoryStorage is verified cleanly.
    redis_storage.redis.ping = AsyncMock(side_effect=OSError("Connection refused"))  # type: ignore[method-assign]
    fallback = await resolve_reachable_fsm_storage(redis_storage, require_redis=False)
    assert isinstance(fallback, MemoryStorage)


@pytest.mark.asyncio
async def test_serverless_debouncer_inline_coalescing_and_redis_error_fallback():
    flushed: list[list[IncomingMessageEvent]] = []

    async def flush_cb(burst: list[IncomingMessageEvent]) -> None:
        flushed.append(burst)

    def _ev(mid: str, text: str) -> IncomingMessageEvent:
        return IncomingMessageEvent(
            workspace_id="ws-1",
            platform="telegram",
            account_id="bc-1",
            contact_id="contact-9",
            contact_name="Karim",
            message_id=mid,
            text=text,
            timestamp=datetime.now(UTC),
        )

    # 1. Without Redis -> immediate inline flush inside submit()
    inline_debouncer = ServerlessDebouncer(debounce_seconds=3.0, redis_client=None)
    await inline_debouncer.submit(_ev("m1", "Salam"), flush_cb)
    assert len(flushed) == 1 and [e.text for e in flushed[0]] == ["Salam"]

    # 2. With Redis -> overlapping bursts coalesce so only latest invocation flushes both
    flushed.clear()
    fake_redis = _FakeAsyncRedis()
    redis_debouncer = ServerlessDebouncer(
        debounce_seconds=0.08,
        max_burst_messages=10,
        redis_client=fake_redis,
        owns_redis=True,
    )

    async def send_two():
        t1 = asyncio.create_task(redis_debouncer.submit(_ev("m2", "Slm"), flush_cb))
        await asyncio.sleep(0.02)
        t2 = asyncio.create_task(redis_debouncer.submit(_ev("m3", "cv?"), flush_cb))
        await asyncio.gather(t1, t2)

    await send_two()
    assert len(flushed) == 1
    assert [e.text for e in flushed[0]] == ["Slm", "cv?"]
    await redis_debouncer.shutdown()
    assert fake_redis.closed is True

    # 3. Broken Redis degrades cleanly to inline flush without dropping message
    flushed.clear()
    broken = ServerlessDebouncer(
        debounce_seconds=1.0,
        redis_client=_FakeAsyncRedis(fail_write=True),
    )
    await broken.submit(_ev("m4", "fallback?"), flush_cb)
    assert len(flushed) == 1 and flushed[0][0].text == "fallback?"


@pytest.mark.asyncio
async def test_telegram_bot_link_status_unlink_and_serverless_e2e_webhook(
    api_ctx, monkeypatch
):
    client = api_ctx["client"]
    sf = api_ctx["session_factory"]

    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "kifi_escalation_bot")
    monkeypatch.setenv("TELEGRAM_BUSINESS_BOT_USERNAME", "kifi_reply_bot")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:ESC_TOKEN_TEST")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "esc_secret_123")
    monkeypatch.setenv("TELEGRAM_BUSINESS_BOT_TOKEN", "654321:BIZ_TOKEN_TEST")
    monkeypatch.setenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", "biz_secret_123")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("LIVE_DEBOUNCE_SECONDS", "3.0")

    # 1. Register user + ready persona
    reg = await client.post(
        "/register",
        json={"email": "tg-e2e@example.com", "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    me = await client.get("/me", headers=headers)
    assert me.status_code == 200
    user_id = uuid.UUID(me.json()["id"])

    async with sf() as session:
        persona = Persona(
            user_id=user_id,
            name="Darija Seller",
            status=PersonaStatus.ready,
            is_active=True,
        )
        session.add(persona)
        await session.commit()

    # 2. Generate /start <token> deep link & inspect status before linking
    link_res = await client.post("/api/v1/integrations/telegram/bot-link", headers=headers)
    assert link_res.status_code == 200
    link_data = link_res.json()
    assert link_data["linked"] is False
    assert link_data["escalation_bot_username"] == "kifi_escalation_bot"
    assert link_data["escalation_bot_url"].startswith(
        "https://t.me/kifi_escalation_bot?start="
    )
    raw_token = link_data["escalation_bot_url"].split("?start=", 1)[1]

    async with sf() as session:
        tok_row = await session.get(
            TelegramLinkToken,
            hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
        )
        assert tok_row is not None and tok_row.used_at is None

    # 3. Build WebhookRuntime under VERCEL=1 -> verify ServerlessDebouncer active & run full E2E
    fake_rag = _FakeRAGBridge("Wa3likoum salam, merhba!")
    runtime = build_webhook_runtime(sf, fake_rag, redis_enabled=False)
    assert isinstance(runtime.pipeline._debouncer, ServerlessDebouncer)

    sent_replies: list[dict] = []

    class _FakeBizBot:
        async def send_chat_action(self, **_kwargs):
            return True

        async def send_message(self, **kwargs):
            sent_replies.append(kwargs)
            return type("Msg", (), {"message_id": 777})()

    # Inject fake bot session inside runtime's business sender + handler bot for offline verification.
    runtime.sender_registry._senders["telegram"]._bot = _FakeBizBot()  # type: ignore[attr-defined]

    app = create_app(
        state_store=InMemoryStateStore(),
        rag_bridge=fake_rag,
        webhook_runtime=runtime,
    )
    # Also test webhook route hitting our ServerlessDebouncer inline path:
    import httpx as _httpx

    async with _httpx.AsyncClient(
        transport=_httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as wh_client:
        # 3a. Simulate Telegram delivering /start <raw_token> to escalation bot webhook
        from aiogram.types import Message as _AiogramMessage

        monkeypatch.setattr(_AiogramMessage, "answer", AsyncMock(return_value=True))
        start_upd = {
            "update_id": 1001,
            "message": {
                "message_id": 11,
                "date": 1767360000,
                "chat": {"id": 990011, "type": "private", "username": "ayoub_dz"},
                "from": {
                    "id": 990011,
                    "is_bot": False,
                    "first_name": "Ayoub",
                    "username": "ayoub_dz",
                },
                "text": f"/start {raw_token}",
                "entities": [{"offset": 0, "length": 6, "type": "bot_command"}],
            },
        }
        res_start = await wh_client.post(
            "/webhooks/telegram/escalation",
            headers={SECRET_TOKEN_HEADER: "esc_secret_123"},
            json=start_upd,
        )
        assert res_start.status_code == 200
        assert res_start.json() == {"status": "processed"}

        # 3b. Simulate Telegram delivering business_connection webhook
        bc_upd = {
            "update_id": 2001,
            "business_connection": {
                "id": "bc-live-1",
                "user": {"id": 990011, "is_bot": False, "first_name": "Ayoub"},
                "user_chat_id": 990011,
                "date": 1767360005,
                "is_enabled": True,
                "rights": {
                    "can_reply": True,
                    "can_read_messages": True,
                    "can_edit_name": True,
                },
            },
        }
        res_bc = await wh_client.post(
            "/webhooks/telegram/business",
            headers={SECRET_TOKEN_HEADER: "biz_secret_123"},
            json=bc_upd,
        )
        assert res_bc.status_code == 200
        assert res_bc.json() == {"status": "processed"}

        # Verify GET /telegram/bot-status reflects linked account + BusinessConnection + extra_rights_warning
        st = await client.get("/api/v1/integrations/telegram/bot-status", headers=headers)
        assert st.status_code == 200
        st_data = st.json()
        assert st_data["linked"] is True
        assert st_data["telegram_chat_id"] == 990011
        assert st_data["business_connected"] is True
        assert st_data["business_can_reply"] is True
        assert "can_edit_name" in st_data["extra_rights_warning"]

        # 3c. Simulate inbound customer business_message -> RAG -> reply inline before HTTP 200 returns!
        bm_upd = {
            "update_id": 2002,
            "business_message": {
                "business_connection_id": "bc-live-1",
                "message_id": 501,
                "date": 1767360010,
                "chat": {"id": 445566, "type": "private", "first_name": "Karim"},
                "from": {"id": 445566, "is_bot": False, "first_name": "Karim"},
                "text": "Salam, kayen livraison?",
            },
        }
        res_bm = await wh_client.post(
            "/webhooks/telegram/business",
            headers={SECRET_TOKEN_HEADER: "biz_secret_123"},
            json=bm_upd,
        )
        assert res_bm.status_code == 200
        assert res_bm.json() == {"status": "processed"}

    # Reply MUST already be sent inline without sleeping 3s in a killed background task!
    assert len(fake_rag.requests) == 1
    assert fake_rag.requests[0].mode == "live_reply"
    assert len(sent_replies) == 1
    assert sent_replies[0]["chat_id"] == 445566
    assert sent_replies[0]["text"] == "Wa3likoum salam, merhba!"
    assert sent_replies[0]["business_connection_id"] == "bc-live-1"

    # 4. Unlink endpoint clears telegram_chat_id
    un = await client.delete("/api/v1/integrations/telegram/bot-link", headers=headers)
    assert un.status_code == 200 and un.json() == {"linked": False}

    async with sf() as session:
        user_row = await session.get(User, user_id)
        assert user_row is not None and user_row.telegram_chat_id is None
        bc_row = await session.scalar(
            select(BusinessConnection).where(
                BusinessConnection.business_connection_id == "bc-live-1"
            )
        )
        assert bc_row is not None and bc_row.can_reply is True

    await runtime.close()
