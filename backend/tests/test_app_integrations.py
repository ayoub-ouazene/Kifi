import io
import json
import uuid
import zipfile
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
from app.services.security import EncryptionError, validate_encryption_key
from db.models import (
    Message,
    Persona,
    SocialConnection,
    SocialConnectionStatus,
    SocialProvider,
)
from integrations.exceptions import TelegramAuthError, TelegramRateLimitError


async def _register_and_persona(
    client,
    session_factory,
    email: str = "soc@example.com",
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    data = resp.json()
    user_id = uuid.UUID(data["user"]["id"])
    async with session_factory() as session:
        persona = Persona(user_id=user_id, name=f"Persona-{user_id.hex[:6]}")
        session.add(persona)
        await session.commit()
        await session.refresh(persona)
        persona_id = persona.id
    return {"Authorization": f"Bearer {data['access_token']}"}, user_id, persona_id


def _make_telegram_messages(count: int = 120) -> list[dict]:
    return [
        {
            "id": i,
            "sender_id": 101 if i % 2 == 0 else 777,
            "is_me": (i % 2 == 1),
            "text": f"Salam message {i}",
            "timestamp": (
                f"2026-12-01T{(10 + i // 3600):02d}:"
                f"{(i // 60) % 60:02d}:{i % 60:02d}+00:00"
            ),
        }
        for i in range(count)
    ]


@pytest.mark.asyncio
async def test_telegram_otp_resend_cancel_postgres_store_and_ingest(
    api_ctx, monkeypatch
):
    client = api_ctx["client"]
    store = api_ctx["store"]
    session_factory = api_ctx["session_factory"]
    headers, user_id, persona_id = await _register_and_persona(
        client, session_factory, "tg@example.com"
    )

    missing = await client.get("/api/v1/integrations/telegram/dialogs", headers=headers)
    assert missing.status_code == 404

    async def fake_send_code(phone_number: str) -> dict:
        return {
            "phone_code_hash": "secret-hash-1",
            "temp_session": "secret-temp-1",
            "delivery_type": "SentCodeTypeApp",
            "next_type": "CodeTypeSms",
            "timeout": 60,
        }

    async def fake_resend_code(
        phone_number: str, phone_code_hash: str, temp_session: str
    ) -> dict:
        assert phone_code_hash == "secret-hash-1"
        return {
            "phone_code_hash": "secret-hash-2",
            "temp_session": "secret-temp-resend",
            "delivery_type": "SentCodeTypeSms",
            "timeout": 120,
        }

    async def fake_cancel_code(
        phone_number: str, phone_code_hash: str, temp_session: str
    ) -> bool:
        assert phone_code_hash == "secret-hash-2"
        return True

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
        return _make_telegram_messages(120)

    from app.routers import integrations as integrations_router
    from app.services import ingestion_bridge

    monkeypatch.setattr(integrations_router, "send_telegram_code", fake_send_code)
    monkeypatch.setattr(integrations_router, "resend_telegram_code", fake_resend_code)
    monkeypatch.setattr(integrations_router, "cancel_telegram_code", fake_cancel_code)
    monkeypatch.setattr(integrations_router, "verify_telegram_code", fake_verify_code)
    monkeypatch.setattr(integrations_router, "verify_telegram_2fa", fake_verify_2fa)
    monkeypatch.setattr(integrations_router, "list_telegram_dialogs", fake_list_dialogs)
    monkeypatch.setattr(ingestion_bridge, "fetch_telegram_history", fake_fetch_history)

    # 1. Send, resend, and cancel OTP flow.
    c_send = await client.post(
        "/api/v1/integrations/telegram/send-code",
        headers=headers,
        json={"phone_number": "+213550000000"},
    )
    assert c_send.status_code == 200
    c_body = c_send.json()
    assert c_body["delivery_type"] == "SentCodeTypeApp"
    assert c_body["next_type"] == "CodeTypeSms"
    assert c_body["timeout"] == 60
    assert "temp_session" not in c_body
    assert "phone_code_hash" not in c_body

    resend_resp = await client.post(
        "/api/v1/integrations/telegram/resend-code",
        headers=headers,
        json={"challenge_id": c_body["challenge_id"]},
    )
    assert resend_resp.status_code == 200
    assert resend_resp.json()["delivery_type"] == "SentCodeTypeSms"

    cancel_resp = await client.post(
        "/api/v1/integrations/telegram/cancel-code",
        headers=headers,
        json={"challenge_id": c_body["challenge_id"]},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json() == {"status": "cancelled", "cancelled": True}
    assert (
        await store.get_json(f"tg:challenge:{user_id}:{c_body['challenge_id']}") is None
    )

    # 2. Full OTP -> 2FA -> PostgreSQL storage -> clear Redis -> dialogs & ingest.
    send_resp = await client.post(
        "/api/v1/integrations/telegram/send-code",
        headers=headers,
        json={"phone_number": "+213550000000"},
    )
    challenge_id = send_resp.json()["challenge_id"]

    verify_resp = await client.post(
        "/api/v1/integrations/telegram/verify-code",
        headers=headers,
        json={"challenge_id": challenge_id, "code": "12345"},
    )
    assert verify_resp.json()["status"] == "2fa_required"

    twofa_resp = await client.post(
        "/api/v1/integrations/telegram/verify-2fa",
        headers=headers,
        json={"challenge_id": challenge_id, "password": "cloud-password"},
    )
    assert twofa_resp.status_code == 200
    assert "secret-persistent-session" not in json.dumps(twofa_resp.json())

    assert await store.get_json(f"tg:challenge:{user_id}:{challenge_id}") is None
    async with session_factory() as session:
        conn = await session.scalar(
            select(SocialConnection).where(
                SocialConnection.user_id == user_id,
                SocialConnection.provider == SocialProvider.telegram,
            )
        )
        assert conn is not None
        assert conn.status == SocialConnectionStatus.active
        assert conn.encrypted_session_string is not None
        assert "secret-persistent-session" not in conn.encrypted_session_string

    store._data.clear()

    dialogs_resp = await client.get(
        "/api/v1/integrations/telegram/dialogs", headers=headers
    )
    assert dialogs_resp.status_code == 200
    assert dialogs_resp.json()["dialogs"][0]["chat_id"] == 101

    ingest_resp = await client.post(
        "/api/v1/integrations/telegram/ingest",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "dialogs": [
                {"chat_id": 101, "name": "Ayoub", "is_user": True, "is_group": False},
                {"chat_id": -202, "name": "Group", "is_user": False, "is_group": True},
                {
                    "chat_id": -303,
                    "name": "Channel",
                    "is_user": False,
                    "is_group": False,
                },
            ],
            "limit": 200,
        },
    )
    assert ingest_resp.status_code == 202
    ingest_body = ingest_resp.json()
    assert ingest_body["status"] == "pending"
    assert ingest_body["job_type"] == "ingest_telegram"
    job_resp = await client.get(
        f"/api/v1/integrations/jobs/{ingest_body['job_id']}",
        headers=headers,
    )
    assert job_resp.status_code == 200
    assert job_resp.json()["status"] == "ready"
    assert job_resp.json()["result"]["messages_saved"] == 120
    # Both group and broadcast channel (is_group=False, is_user=False) are skipped.
    assert fetched_calls == [101]

    async with session_factory() as session:
        msg_count = await session.scalar(select(func.count(Message.message_id)))
        assert msg_count is not None and msg_count > 0


@pytest.mark.asyncio
async def test_telegram_rate_limit_maps_to_429_with_retry_after(api_ctx, monkeypatch):
    client = api_ctx["client"]
    headers, _, _ = await _register_and_persona(
        client, api_ctx["session_factory"], "rate@example.com"
    )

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
async def test_reddit_oauth_postgres_refresh_and_data_warehouse(api_ctx):
    client = api_ctx["client"]
    store = api_ctx["store"]
    session_factory = api_ctx["session_factory"]
    headers, user_id, persona_id = await _register_and_persona(
        client, session_factory, "reddit@example.com"
    )

    login_resp = await client.get(
        "/api/v1/integrations/reddit/login",
        headers=headers,
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    state = parse_qs(urlparse(login_resp.headers["location"]).query)["state"][0]

    pm_children = [
        {
            "kind": "t4",
            "data": {
                "name": f"t4_{i}",
                "first_message_name": "t4_0",
                "author": "kifi_redditor" if i % 2 else "friend",
                "dest": "friend" if i % 2 else "kifi_redditor",
                "subject": "Hello",
                "body": f"Salam Reddit {i}",
                "created_utc": 1700000000.0 + i * 200,
            },
        }
        for i in range(110)
    ]

    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "access_token": "reddit-access-1",
                    "refresh_token": "reddit-refresh-1",
                    "expires_in": 10,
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
            json={"kind": "Listing", "data": {"after": None, "children": pm_children}},
        )
    )

    cb_resp = await client.get(
        "/api/v1/integrations/reddit/callback",
        params={"code": "reddit-code", "state": state},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert await store.get_json(f"reddit:state:{state}") is None

    async with session_factory() as session:
        conn = await session.scalar(
            select(SocialConnection).where(
                SocialConnection.user_id == user_id,
                SocialConnection.provider == SocialProvider.reddit,
            )
        )
        assert conn is not None
        assert conn.encrypted_access_token is not None
        assert "reddit-access-1" not in conn.encrypted_access_token
    store._data.clear()

    ingest_resp = await client.post(
        "/api/v1/integrations/reddit/ingest",
        headers=headers,
        json={"persona_id": str(persona_id), "max_pages": 2},
    )
    assert ingest_resp.status_code == 202
    job_id = ingest_resp.json()["job_id"]
    job_resp = await client.get(
        f"/api/v1/integrations/jobs/{job_id}",
        headers=headers,
    )
    assert job_resp.status_code == 200
    assert job_resp.json()["status"] == "ready"
    assert job_resp.json()["result"]["messages_saved"] == 110

    async with session_factory() as session:
        msg_count = await session.scalar(select(func.count(Message.message_id)))
        assert msg_count == 110


@pytest.mark.asyncio
async def test_zip_upload_selection_and_push_only_selected_to_rag(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "zip@example.com"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for thread_idx, conv_id in enumerate(("thread_keep", "thread_drop")):
            payload = {
                "title": f"Friend {thread_idx}",
                "participants": [{"name": "Me"}, {"name": f"Friend {thread_idx}"}],
                "messages": [
                    {
                        "sender_name": ("Me" if i % 2 == 0 else f"Friend {thread_idx}"),
                        "timestamp_ms": 1700000000000 + i * 180000,
                        "content": f"Message {i} in {conv_id}",
                    }
                    for i in range(105)
                ],
            }
            zf.writestr(
                f"messages/inbox/{conv_id}/message_1.json",
                json.dumps(payload),
            )

    upload_resp = await client.post(
        "/api/v1/integrations/zip/upload",
        headers=headers,
        data={"persona_id": str(persona_id), "owner_name": "Me"},
        files={"file": ("export.zip", buf.getvalue(), "application/zip")},
    )
    assert upload_resp.status_code == 202
    upload_body = upload_resp.json()
    assert upload_body["status"] == "pending"
    assert upload_body["job_type"] == "ingest_zip"
    upload_job = await client.get(
        f"/api/v1/integrations/jobs/{upload_body['job_id']}",
        headers=headers,
    )
    assert upload_job.status_code == 200
    assert upload_job.json()["status"] == "ready"
    up_result = upload_job.json()["result"]
    assert up_result["platform"] == "instagram"
    assert up_result["conversations_saved"] == 2
    assert up_result["messages_saved"] == 210

    list_resp = await client.get(
        "/api/v1/integrations/conversations",
        headers=headers,
        params={"persona_id": str(persona_id)},
    )
    assert list_resp.status_code == 200
    assert len(list_resp.json()["conversations"]) == 2

    sel_resp = await client.patch(
        "/api/v1/integrations/conversations/selection",
        headers=headers,
        json={
            "persona_id": str(persona_id),
            "conversation_ids": ["thread_drop"],
            "is_selected": False,
        },
    )
    assert sel_resp.status_code == 200
    assert sel_resp.json()["updated_messages"] == 105

    rag_resp = await client.post(
        "/api/v1/integrations/rag/index",
        headers=headers,
        json={"persona_id": str(persona_id)},
    )
    assert rag_resp.status_code == 202
    rag_job = await client.get(
        f"/api/v1/integrations/jobs/{rag_resp.json()['job_id']}",
        headers=headers,
    )
    assert rag_job.status_code == 200
    assert rag_job.json()["status"] == "ready"
    assert rag_job.json()["result"]["conversations_indexed"] == 1
    assert rag_job.json()["result"]["messages_indexed"] == 105


def test_ingestion_adapters_and_mojibake_metadata_preserved():
    # "ZoÃ©" is mojibake for "Zoé"; clean_messages() repairs participant_name to "Zoé".
    tg_doc = telegram_to_messages_document(
        dialog_name="ZoÃ©",
        owner_name="Chouaib",
        raw_messages=[
            {
                "id": i,
                "sender_id": 10 if i % 2 == 0 else 20,
                "is_me": (i % 2 == 1),
                "text": (f"Salam number {i}" if i > 0 else "Call me at 0550123456"),
                "timestamp": f"2026-12-01T10:{i // 60:02d}:{i % 60:02d}+00:00",
            }
            for i in range(120)
        ],
    )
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
    assert prepared[0]["participant_name"] == "Zoé"
    assert prepared[0]["metadata"] == {
        "user_id": "u1",
        "persona_id": "p1",
        "platform": "telegram",
        "chat_id": "101",
    }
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
    assert reddit_docs[0][0] == "t4_1"


def test_validate_encryption_key_rejects_empty_and_invalid(api_ctx):
    validate_encryption_key(api_ctx["fernet_key"])
    with pytest.raises(EncryptionError):
        validate_encryption_key("")
    with pytest.raises(EncryptionError):
        validate_encryption_key("not-a-valid-fernet-key")


@pytest.mark.asyncio
async def test_telegram_revoked_session_marks_connection_revoked(api_ctx, monkeypatch):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, user_id, _ = await _register_and_persona(
        client, session_factory, "revoked@example.com"
    )

    from app.services.social_store import save_telegram_connection

    async with session_factory() as session:
        await save_telegram_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            session_string="revoked-session",
            user_info={"id": 888, "username": "revoked_user"},
        )

    async def fake_list_dialogs(_session: str, limit: int = 100) -> list[dict]:
        raise TelegramAuthError("Session revoked")

    from app.routers import integrations as integrations_router

    monkeypatch.setattr(integrations_router, "list_telegram_dialogs", fake_list_dialogs)

    resp = await client.get("/api/v1/integrations/telegram/dialogs", headers=headers)
    assert resp.status_code == 400

    async with session_factory() as session:
        conn = await session.scalar(
            select(SocialConnection).where(
                SocialConnection.user_id == user_id,
                SocialConnection.provider == SocialProvider.telegram,
            )
        )
        assert conn is not None
        assert conn.status == SocialConnectionStatus.revoked
        assert conn.encrypted_session_string is None


@pytest.mark.asyncio
async def test_zip_upload_enforces_byte_limit_before_buffering(api_ctx, monkeypatch):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, _, persona_id = await _register_and_persona(
        client, session_factory, "zipcap@example.com"
    )

    from app.routers import integrations as integrations_router

    monkeypatch.setattr(integrations_router, "MAX_ZIP_UPLOAD_BYTES", 100)
    monkeypatch.setattr(integrations_router, "_ZIP_READ_CHUNK_BYTES", 32)

    oversized_resp = await client.post(
        "/api/v1/integrations/zip/upload",
        headers=headers,
        data={"persona_id": str(persona_id), "owner_name": "Me"},
        files={"file": ("big.zip", b"x" * 200, "application/zip")},
    )
    assert oversized_resp.status_code == 413


@pytest.mark.asyncio
@respx.mock
async def test_reddit_refresh_api_error_returns_502_and_token_error_expires(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, user_id, persona_id = await _register_and_persona(
        client, session_factory, "redditerr@example.com"
    )

    from app.services.social_store import save_reddit_connection

    async with session_factory() as session:
        await save_reddit_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            tokens={
                "access_token": "old-acc",
                "refresh_token": "ref-tok",
                "expires_in": -10,
                "scope": "identity",
            },
            profile={"id": "r-err", "name": "kifi_err"},
        )

    # 1. Transient Reddit 503 during refresh -> 502 Bad Gateway (status remains active).
    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=httpx.Response(503)
    )
    # Wait: refresh_reddit_token raises RedditTokenError on non-200 HTTP in integrations/reddit.py;
    # test both RedditAPIError (via monkeypatch) -> 502 and RedditTokenError -> 401 + expired.
    from app.routers import integrations as integrations_router
    from integrations.exceptions import RedditAPIError

    async def fake_refresh_api_error(_refresh_tok: str) -> dict:
        raise RedditAPIError("Reddit upstream 503")

    orig_refresh = integrations_router.refresh_reddit_token
    integrations_router.refresh_reddit_token = fake_refresh_api_error
    try:
        api_err_resp = await client.post(
            "/api/v1/integrations/reddit/ingest",
            headers=headers,
            json={"persona_id": str(persona_id), "max_pages": 1},
        )
        assert api_err_resp.status_code == 502
    finally:
        integrations_router.refresh_reddit_token = orig_refresh

    # 2. Revoked refresh token (HTTP 400 -> RedditTokenError) -> 401 + connection marked expired.
    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    tok_err_resp = await client.post(
        "/api/v1/integrations/reddit/ingest",
        headers=headers,
        json={"persona_id": str(persona_id), "max_pages": 1},
    )
    assert tok_err_resp.status_code == 401

    async with session_factory() as session:
        conn = await session.scalar(
            select(SocialConnection).where(
                SocialConnection.user_id == user_id,
                SocialConnection.provider == SocialProvider.reddit,
            )
        )
        assert conn is not None
        assert conn.status == SocialConnectionStatus.expired
        assert conn.encrypted_access_token is None


@pytest.mark.asyncio
async def test_social_store_updates_corrupt_decrypt_and_route_errors(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]
    headers, user_id, _ = await _register_and_persona(
        client, session_factory, "edge@example.com"
    )

    from cryptography.fernet import Fernet

    from app.services.social_store import (
        SocialConnectionNotFoundError,
        load_reddit_connection,
        load_telegram_session,
        mark_social_connection_status,
        save_reddit_connection,
        save_telegram_connection,
    )

    async with session_factory() as session:
        # Update existing Telegram & Reddit rows in place.
        await save_telegram_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            session_string="tg-s1",
            user_info={"id": 12, "username": "u1"},
        )
        await save_telegram_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            session_string="tg-s2",
            user_info={"id": 12, "username": "u2"},
        )
        loaded_tg, info = await load_telegram_session(
            session, api_ctx["fernet_key"], user_id
        )
        assert loaded_tg == "tg-s2"
        assert info["username"] == "u2"

        await save_reddit_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            tokens={
                "access_token": "r1",
                "refresh_token": "rf1",
                "expires_in": 3600,
                "scope": "identity",
            },
            profile={"id": "rid", "name": "rname"},
        )
        await save_reddit_connection(
            session=session,
            encryption_key=api_ctx["fernet_key"],
            user_id=user_id,
            tokens={"access_token": "r2", "expires_in": 3600, "scope": "identity"},
            profile={"id": "rid", "name": "rname2"},
        )
        loaded_rd = await load_reddit_connection(
            session, api_ctx["fernet_key"], user_id
        )
        assert loaded_rd["access_token"] == "r2"
        assert loaded_rd["refresh_token"] == "rf1"

        # Wrong encryption key triggers SocialConnectionNotFoundError cleanly.
        wrong_key = Fernet.generate_key().decode("utf-8")
        with pytest.raises(SocialConnectionNotFoundError):
            await load_telegram_session(session, wrong_key, user_id)
        with pytest.raises(SocialConnectionNotFoundError):
            await load_reddit_connection(session, wrong_key, user_id)

        # No-op mark status on non-existent user does not error.
        await mark_social_connection_status(
            session,
            uuid.uuid4(),
            SocialProvider.telegram,
            SocialConnectionStatus.revoked,
        )

    # Expired/missing Telegram OTP challenge returns 400 across OTP endpoints.
    for path, body in (
        ("/api/v1/integrations/telegram/resend-code", {"challenge_id": "missing"}),
        ("/api/v1/integrations/telegram/cancel-code", {"challenge_id": "missing"}),
        (
            "/api/v1/integrations/telegram/verify-code",
            {"challenge_id": "missing", "code": "123"},
        ),
        (
            "/api/v1/integrations/telegram/verify-2fa",
            {"challenge_id": "missing", "password": "pw"},
        ),
    ):
        resp = await client.post(path, headers=headers, json=body)
        assert resp.status_code == 400

    # Non-existent persona returns 404 across ZIP upload and data_warehouse endpoints.
    missing_persona = str(uuid.uuid4())
    assert (
        await client.post(
            "/api/v1/integrations/zip/upload",
            headers=headers,
            data={"persona_id": missing_persona, "owner_name": "Me"},
            files={"file": ("bad.zip", b"not-a-zip", "application/zip")},
        )
    ).status_code == 404
    assert (
        await client.get(
            "/api/v1/integrations/conversations",
            headers=headers,
            params={"persona_id": missing_persona},
        )
    ).status_code == 404
    assert (
        await client.patch(
            "/api/v1/integrations/conversations/selection",
            headers=headers,
            json={
                "persona_id": missing_persona,
                "conversation_ids": ["c1"],
                "is_selected": False,
            },
        )
    ).status_code == 404
    assert (
        await client.post(
            "/api/v1/integrations/rag/index",
            headers=headers,
            json={"persona_id": missing_persona},
        )
    ).status_code == 404
