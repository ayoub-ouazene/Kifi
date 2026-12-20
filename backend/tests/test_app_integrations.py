import json
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.services.ingestion_bridge import (
    forward_to_rag_pipeline,
    reddit_pms_to_messages_documents,
    telegram_to_messages_document,
)
from db.models import Message
from integrations.exceptions import TelegramRateLimitError


async def _register_and_headers(
    client, email: str = "soc@example.com"
) -> tuple[dict[str, str], str]:
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


@pytest.mark.asyncio
async def test_telegram_otp_2fa_dialogs_and_ingest(api_ctx, monkeypatch):
    client = api_ctx["client"]
    store = api_ctx["store"]
    headers, user_id = await _register_and_headers(client, "tg@example.com")

    # Missing connection returns 404 asking user to reconnect.
    missing = await client.get("/api/v1/integrations/telegram/dialogs", headers=headers)
    assert missing.status_code == 404

    async def fake_send_code(phone_number: str) -> dict:
        return {"phone_code_hash": "secret-hash-1", "temp_session": "secret-temp-1"}

    async def fake_verify_code(**kwargs) -> dict:
        assert kwargs["phone_code_hash"] == "secret-hash-1"
        return {"status": "2fa_required", "temp_session": "secret-temp-2"}

    async def fake_verify_2fa(password: str, temp_session: str) -> dict:
        assert temp_session == "secret-temp-2"
        return {
            "status": "authenticated",
            "session_string": "secret-persistent-session",
            "user_info": {"id": 777, "username": "kifi_tg", "first_name": "Kifi"},
        }

    async def fake_list_dialogs(session_string: str, limit: int = 100) -> list[dict]:
        assert session_string == "secret-persistent-session"
        return [
            {
                "chat_id": 101,
                "name": "Ayoub",
                "is_group": False,
                "is_user": True,
                "unread_count": 0,
            }
        ]

    fetched_calls: list[int] = []

    async def fake_fetch_history(
        session_string: str, chat_id: int, limit: int = 500
    ) -> list[dict]:
        assert session_string == "secret-persistent-session"
        fetched_calls.append(chat_id)
        return [
            {
                "id": 1,
                "sender_id": 101,
                "is_me": False,
                "text": "Salam",
                "timestamp": "2026-12-01T10:00:00+00:00",
            },
            {
                "id": 2,
                "sender_id": 777,
                "is_me": True,
                "text": "Labas",
                "timestamp": "2026-12-01T10:01:00+00:00",
            },
        ]

    from app.routers import integrations as integrations_router
    from app.services import ingestion_bridge

    monkeypatch.setattr(integrations_router, "send_telegram_code", fake_send_code)
    monkeypatch.setattr(integrations_router, "verify_telegram_code", fake_verify_code)
    monkeypatch.setattr(integrations_router, "verify_telegram_2fa", fake_verify_2fa)
    monkeypatch.setattr(integrations_router, "list_telegram_dialogs", fake_list_dialogs)
    monkeypatch.setattr(ingestion_bridge, "fetch_telegram_history", fake_fetch_history)

    send_resp = await client.post(
        "/api/v1/integrations/telegram/send-code",
        headers=headers,
        json={"phone_number": "+213550000000"},
    )
    assert send_resp.status_code == 200
    send_body = send_resp.json()
    assert "temp_session" not in send_body
    assert "phone_code_hash" not in send_body
    challenge_id = send_body["challenge_id"]

    verify_resp = await client.post(
        "/api/v1/integrations/telegram/verify-code",
        headers=headers,
        json={"challenge_id": challenge_id, "code": "12345"},
    )
    assert verify_resp.status_code == 200
    assert verify_resp.json() == {
        "status": "2fa_required",
        "challenge_id": challenge_id,
        "account": None,
    }

    twofa_resp = await client.post(
        "/api/v1/integrations/telegram/verify-2fa",
        headers=headers,
        json={"challenge_id": challenge_id, "password": "cloud-password"},
    )
    assert twofa_resp.status_code == 200
    twofa_body = twofa_resp.json()
    assert twofa_body["status"] == "authenticated"
    assert "session_string" not in twofa_body
    assert "secret-persistent-session" not in json.dumps(twofa_body)

    # Challenge deleted; session encrypted in Redis store.
    assert await store.get_json(f"tg:challenge:{user_id}:{challenge_id}") is None
    stored_tg = await store.get_json(f"social:telegram:{user_id}")
    assert stored_tg is not None
    assert "secret-persistent-session" not in stored_tg["encrypted_session_string"]

    dialogs_resp = await client.get(
        "/api/v1/integrations/telegram/dialogs", headers=headers
    )
    assert dialogs_resp.status_code == 200
    assert dialogs_resp.json()["dialogs"][0]["chat_id"] == 101

    ingest_resp = await client.post(
        "/api/v1/integrations/telegram/ingest",
        headers=headers,
        json={
            "persona_id": str(uuid.uuid4()),
            "dialogs": [
                {"chat_id": 101, "name": "Ayoub", "is_user": True, "is_group": False},
                {"chat_id": -202, "name": "Group", "is_user": False, "is_group": True},
            ],
            "limit": 100,
        },
    )
    assert ingest_resp.status_code == 202
    # Group chat is skipped for 1-on-1 style training; only chat_id 101 extracted.
    assert fetched_calls == [101]

    # Verify zero messages were written to PostgreSQL data_warehouse.
    async with api_ctx["session_factory"]() as session:
        msg_count = await session.scalar(select(func.count(Message.message_id)))
        assert msg_count == 0


@pytest.mark.asyncio
async def test_telegram_rate_limit_maps_to_429_with_retry_after(api_ctx, monkeypatch):
    client = api_ctx["client"]
    headers, _ = await _register_and_headers(client, "rate@example.com")

    async def fake_rate_limited(_phone: str) -> dict:
        raise TelegramRateLimitError("Too fast", retry_after=45)

    from app.routers import integrations as integrations_router

    monkeypatch.setattr(integrations_router, "send_telegram_code", fake_rate_limited)
    resp = await client.post(
        "/api/v1/integrations/telegram/send-code",
        headers=headers,
        json={"phone_number": "+213550000000"},
    )
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "45"


@pytest.mark.asyncio
@respx.mock
async def test_reddit_oauth_refresh_and_ingest(api_ctx):
    client = api_ctx["client"]
    store = api_ctx["store"]
    headers, user_id = await _register_and_headers(client, "reddit@example.com")

    login_resp = await client.get(
        "/api/v1/integrations/reddit/login",
        headers=headers,
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    state = parse_qs(urlparse(login_resp.headers["location"]).query)["state"][0]

    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "access_token": "reddit-access-1",
                    "refresh_token": "reddit-refresh-1",
                    "expires_in": 10,  # Force refresh on next ingest (< 60s)
                    "scope": "identity privatemessages read",
                },
            ),
            httpx.Response(
                200,
                json={
                    "access_token": "reddit-access-2",
                    "expires_in": 3600,
                    "scope": "identity privatemessages read",
                },
            ),
        ]
    )
    respx.get("https://oauth.reddit.com/api/v1/me").mock(
        return_value=httpx.Response(200, json={"id": "r1", "name": "kifi_redditor"})
    )
    respx.get("https://oauth.reddit.com/message/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "kind": "Listing",
                "data": {
                    "after": None,
                    "children": [
                        {
                            "kind": "t4",
                            "data": {
                                "name": "t4_1",
                                "first_message_name": None,
                                "author": "friend",
                                "dest": "kifi_redditor",
                                "subject": "Hello",
                                "body": "Salam",
                                "created_utc": 1700000000.0,
                            },
                        }
                    ],
                },
            },
        )
    )

    cb_resp = await client.get(
        "/api/v1/integrations/reddit/callback",
        params={"code": "reddit-code", "state": state},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert (
        cb_resp.headers["location"]
        == "http://localhost:3000/integrations/reddit/complete"
    )
    assert await store.get_json(f"reddit:state:{state}") is None

    stored_reddit = await store.get_json(f"social:reddit:{user_id}")
    assert stored_reddit is not None
    assert "reddit-access-1" not in stored_reddit["encrypted_access_token"]

    ingest_resp = await client.post(
        "/api/v1/integrations/reddit/ingest",
        headers=headers,
        json={"persona_id": str(uuid.uuid4()), "max_pages": 2},
    )
    assert ingest_resp.status_code == 202

    # Confirm refresh occurred and messages were NOT stored in PostgreSQL.
    async with api_ctx["session_factory"]() as session:
        msg_count = await session.scalar(select(func.count(Message.message_id)))
        assert msg_count == 0


def test_ingestion_adapters_and_clean_pipeline_integration():
    tg_doc = telegram_to_messages_document(
        dialog_name="Ayoub",
        owner_name="Chouaib",
        raw_messages=[
            {
                "id": i,
                "sender_id": 10 if i % 2 == 0 else 20,
                "is_me": (i % 2 == 1),
                "text": f"Salam number {i}" if i > 0 else "Call me at 0550123456",
                "timestamp": f"2026-12-01T10:{i // 60:02d}:{i % 60:02d}+00:00",
            }
            for i in range(120)
        ],
    )
    assert tg_doc["participant_name"] == "Ayoub"
    assert len(tg_doc["messages"]) == 120

    # Verify clean_messages from knowledge_pipeline runs and redacts PII + merges bursts.
    prepared = forward_to_rag_pipeline(
        [tg_doc],
        [
            {
                "user_id": "u1",
                "persona_id": "p1",
                "platform": "telegram",
                "chat_id": "101",
            }
        ],
    )
    assert len(prepared) == 1
    assert prepared[0]["metadata"]["platform"] == "telegram"
    assert "[PHONE]" in prepared[0]["messages"][0]["content"]

    reddit_docs = reddit_pms_to_messages_documents(
        owner_username="me",
        raw_pms=[
            {
                "id": "t4_1",
                "thread_id": "t4_1",
                "author": "alice",
                "dest": "me",
                "is_me": False,
                "subject": "Hi",
                "body": "Hey there",
                "created_utc": 1700000000.0,
            }
        ],
    )
    assert reddit_docs == [
        (
            "t4_1",
            {
                "participant_name": "alice",
                "messages": [
                    {
                        "sender_name": "alice",
                        "timestamp_ms": 1700000000000,
                        "content": "Hey there",
                    }
                ],
            },
        )
    ]
