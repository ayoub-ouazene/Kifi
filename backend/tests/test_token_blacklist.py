"""Tests for JWT logout, token blacklisting, and expiry-backed revocation."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.config import get_settings
from app.services.security import create_access_token, decode_access_token_payload
from app.services.state_store import InMemoryStateStore
from app.services.token_blacklist import (
    is_access_token_revoked,
    revoke_access_token,
)
from db.models import Persona, PersonaStatus


async def _register(client, email: str) -> str:
    """Register a user and return its access token."""
    response = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_logout_blacklists_token_and_new_login_still_works(api_ctx):
    client = api_ctx["client"]
    token = await _register(client, "logout@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    me = await client.get("/me", headers=headers)
    assert me.status_code == 200

    logout = await client.post("/logout", headers=headers)
    assert logout.status_code == 200
    assert logout.json() == {"status": "logged_out"}

    revoked_me = await client.get("/me", headers=headers)
    assert revoked_me.status_code == 401
    assert "revoked" in revoked_me.json()["detail"].lower()

    second_logout = await client.post("/logout", headers=headers)
    assert second_logout.status_code == 200

    login = await client.post(
        "/login",
        json={"email": "logout@example.com", "password": "strong-password-123"},
    )
    assert login.status_code == 200
    new_token = login.json()["access_token"]
    assert new_token != token

    new_me = await client.get(
        "/me",
        headers={"Authorization": f"Bearer {new_token}"},
    )
    assert new_me.status_code == 200


@pytest.mark.asyncio
async def test_logout_rejects_missing_and_invalid_tokens(api_ctx):
    client = api_ctx["client"]

    missing = await client.post("/logout")
    assert missing.status_code == 401

    invalid = await client.post(
        "/logout",
        headers={"Authorization": "Bearer not-a-real-jwt"},
    )
    assert invalid.status_code == 401


@pytest.mark.asyncio
async def test_cookie_token_is_blacklisted_after_logout(api_ctx):
    client = api_ctx["client"]
    token = await _register(client, "cookie-logout@example.com")

    before = await client.get("/me", cookies={"access_token": token})
    assert before.status_code == 200

    logout = await client.post("/logout", cookies={"access_token": token})
    assert logout.status_code == 200

    after = await client.get("/me", cookies={"access_token": token})
    assert after.status_code == 401


@pytest.mark.asyncio
async def test_developer_agent_inference_rejects_revoked_jwt(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]

    registered = await client.post(
        "/register",
        json={"email": "agent-logout@example.com", "password": "strong-password-123"},
    )
    assert registered.status_code == 201, registered.text
    payload = registered.json()
    token = payload["access_token"]
    user_id = uuid.UUID(payload["user"]["id"])

    persona = Persona(
        user_id=user_id,
        name="Agent Persona",
        status=PersonaStatus.ready,
    )
    async with session_factory() as session:
        session.add(persona)
        await session.commit()
        await session.refresh(persona)

    headers = {"Authorization": f"Bearer {token}"}
    logout = await client.post("/logout", headers=headers)
    assert logout.status_code == 200

    rejected = await client.post(
        f"/api/v1/agents/{persona.id}/generate-reply",
        headers=headers,
        json={"message": "hello"},
    )
    assert rejected.status_code == 401
    assert "revoked" in rejected.json()["detail"].lower()


@pytest.mark.asyncio
async def test_blacklist_entry_expires_with_token_ttl(test_env, monkeypatch):
    settings = get_settings()
    store = InMemoryStateStore()
    clock = [1000.0]
    monkeypatch.setattr(
        "app.services.state_store.time.monotonic",
        lambda: clock[0],
    )

    token = create_access_token(
        uuid.uuid4(),
        settings,
        expires_delta=timedelta(seconds=120),
    )
    decoded = decode_access_token_payload(token, settings)
    assert decoded.jti is not None

    assert (
        await is_access_token_revoked(
            store,
            token,
            settings,
            decoded=decoded,
        )
        is False
    )

    await revoke_access_token(store, token, settings)
    assert (
        await is_access_token_revoked(
            store,
            token,
            settings,
            decoded=decoded,
        )
        is True
    )

    clock[0] += 121.0
    assert (
        await is_access_token_revoked(
            store,
            token,
            settings,
            decoded=decoded,
        )
        is False
    )


@pytest.mark.asyncio
async def test_legacy_token_without_jti_uses_hashed_fallback_key(test_env):
    settings = get_settings()
    store = InMemoryStateStore()
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    decoded = decode_access_token_payload(token, settings)
    assert decoded.jti is None

    await revoke_access_token(store, token, settings)
    assert (
        await is_access_token_revoked(
            store,
            token,
            settings,
            decoded=decoded,
        )
        is True
    )


@pytest.mark.asyncio
async def test_logout_clears_cookie_with_matching_security_flags(api_ctx, monkeypatch):
    client = api_ctx["client"]
    token = await _register(client, "secure-cookie-logout@example.com")
    monkeypatch.setenv("COOKIE_SECURE", "true")

    logout = await client.post("/logout", cookies={"access_token": token})
    assert logout.status_code == 200

    set_cookie_headers = logout.headers.get_list("set-cookie")
    matching = [
        header
        for header in set_cookie_headers
        if header.lower().startswith("access_token=")
    ]
    assert matching, set_cookie_headers
    cookie_header = matching[0].lower()
    assert "max-age=0" in cookie_header
    assert "path=/" in cookie_header
    assert "httponly" in cookie_header
    assert "secure" in cookie_header
    assert "samesite=lax" in cookie_header
