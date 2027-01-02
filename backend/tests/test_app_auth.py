from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
import respx
from sqlalchemy import select

from app.config import get_settings
from app.main import create_app
from app.services.security import create_access_token
from app.services.state_store import InMemoryStateStore
from db.models import AuthProvider, User


@pytest.mark.asyncio
async def test_health_check_ok(api_ctx):
    client = api_ctx["client"]
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok", "redis": "ok"}


@pytest.mark.asyncio
async def test_register_login_and_me_flow(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]

    reg = await client.post(
        "/register",
        json={"email": "Beginner@Example.com", "password": "strong-password-123"},
    )
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["token_type"] == "bearer"
    assert reg_body["user"]["email"] == "beginner@example.com"
    assert reg_body["user"]["auth_provider"] == "local"
    assert "password_hash" not in reg_body["user"]

    async with session_factory() as session:
        db_user = await session.scalar(
            select(User).where(User.email == "beginner@example.com")
        )
        assert db_user is not None
        assert db_user.auth_provider == AuthProvider.local
        assert db_user.provider_user_id is None
        assert db_user.password_hash is not None
        assert db_user.password_hash.startswith("$argon2")

    dup = await client.post(
        "/register",
        json={"email": "beginner@example.com", "password": "strong-password-123"},
    )
    assert dup.status_code == 409

    bad_login = await client.post(
        "/login",
        json={"email": "beginner@example.com", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    login = await client.post(
        "/login",
        json={"email": "beginner@example.com", "password": "strong-password-123"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "beginner@example.com"
    assert "password_hash" not in me.json()


@pytest.mark.asyncio
async def test_me_rejects_expired_and_invalid_tokens(api_ctx):
    client = api_ctx["client"]
    settings = get_settings()

    unauth = await client.get("/me")
    assert unauth.status_code == 401

    expired = create_access_token(
        user_id="00000000-0000-0000-0000-000000000001",
        settings=settings,
        expires_delta=timedelta(seconds=-10),
    )
    exp_resp = await client.get("/me", headers={"Authorization": f"Bearer {expired}"})
    assert exp_resp.status_code == 401

    wrong_alg = jwt.encode(
        {"sub": "00000000-0000-0000-0000-000000000001", "type": "access"},
        settings.jwt_secret_key,
        algorithm="HS512",
    )
    alg_resp = await client.get("/me", headers={"Authorization": f"Bearer {wrong_alg}"})
    assert alg_resp.status_code == 401


@pytest.mark.asyncio
@respx.mock
async def test_google_oauth_login_and_callback(api_ctx):
    client = api_ctx["client"]

    login_resp = await client.get("/auth/google/login", follow_redirects=False)
    assert login_resp.status_code == 302
    state_cookie = login_resp.cookies.get("oauth_state")
    assert state_cookie
    redirect_params = parse_qs(urlparse(login_resp.headers["location"]).query)
    assert redirect_params["state"] == [state_cookie]

    # Invalid state must be rejected and cookie cleared without calling Google.
    bad_cb = await client.get(
        "/auth/google/callback",
        params={"code": "auth-code", "state": "wrong-state"},
        cookies={"oauth_state": state_cookie},
        follow_redirects=False,
    )
    assert bad_cb.status_code == 401

    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "google-secret-tok"})
    )
    respx.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={
                "sub": "google-sub-42",
                "email": "oauth@example.com",
                "name": "OAuth User",
            },
        )
    )

    cb_resp = await client.get(
        "/auth/google/callback",
        params={"code": "auth-code", "state": state_cookie},
        cookies={"oauth_state": state_cookie},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    dest = cb_resp.headers["location"]
    assert dest == "http://localhost:3000/auth/complete"
    assert "token=" not in dest
    assert "google-secret-tok" not in dest

    jwt_cookie = cb_resp.cookies.get("access_token")
    assert jwt_cookie
    me = await client.get("/me", cookies={"access_token": jwt_cookie})
    assert me.status_code == 200
    assert me.json()["email"] == "oauth@example.com"
    assert me.json()["auth_provider"] == "google"


@pytest.mark.asyncio
async def test_meta_sso_routes_disabled(api_ctx):
    client = api_ctx["client"]

    login_resp = await client.get("/auth/meta/login", follow_redirects=False)
    cb_resp = await client.get(
        "/auth/meta/callback",
        params={"code": "meta-code", "state": "meta-state"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 404
    assert cb_resp.status_code == 404


@pytest.mark.asyncio
@respx.mock
async def test_oauth_rejects_cross_provider_email_collision(api_ctx):
    client = api_ctx["client"]

    reg = await client.post(
        "/register",
        json={"email": "taken@example.com", "password": "strong-password-123"},
    )
    assert reg.status_code == 201

    login_resp = await client.get("/auth/google/login", follow_redirects=False)
    state_cookie = login_resp.cookies.get("oauth_state")

    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "google-tok"})
    )
    respx.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={"sub": "google-attacker-sub", "email": "taken@example.com"},
        )
    )

    cb_resp = await client.get(
        "/auth/google/callback",
        params={"code": "auth-code", "state": state_cookie},
        cookies={"oauth_state": state_cookie},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 409
    assert not cb_resp.cookies.get("access_token")


@pytest.mark.asyncio
async def test_app_lifespan_wires_rag_bridge_safely(monkeypatch):
    monkeypatch.setenv("RAG_WS_API_KEY", "")
    store = InMemoryStateStore()
    app = create_app(state_store=store)
    assert hasattr(app.state, "rag_bridge")

    async with app.router.lifespan_context(app):
        assert app.state.rag_bridge is not None
        assert app.state.rag_bridge.is_connected is False


@pytest.mark.asyncio
@respx.mock
async def test_google_oauth_cross_site_sets_samesite_none_and_exchange_code(
    api_ctx, monkeypatch
):
    """Cross-site HTTPS OAuth sets SameSite=none cookie and exchanges fragment code."""
    client = api_ctx["client"]
    monkeypatch.setenv("COOKIE_SECURE", "true")
    monkeypatch.setenv("FRONTEND_URL", "https://kifi-dz.vercel.app")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://kifi-backend.vercel.app")
    monkeypatch.setenv(
        "ALLOWED_REDIRECT_URLS",
        "https://kifi-dz.vercel.app,https://kifi-backend.vercel.app",
    )

    login_resp = await client.get("/auth/google/login", follow_redirects=False)
    assert login_resp.status_code == 302
    state_cookie = login_resp.cookies.get("oauth_state")
    assert state_cookie

    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "google-secret-tok"})
    )
    respx.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
        return_value=httpx.Response(
            200,
            json={
                "sub": "google-sub-cross-site",
                "email": "crosssite@example.com",
                "name": "Cross Site User",
            },
        )
    )

    cb_resp = await client.get(
        "/auth/google/callback",
        params={"code": "auth-code", "state": state_cookie},
        cookies={"oauth_state": state_cookie},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    dest = cb_resp.headers["location"]
    parsed_dest = urlparse(dest)
    assert f"{parsed_dest.scheme}://{parsed_dest.netloc}{parsed_dest.path}" == (
        "https://kifi-dz.vercel.app/auth/complete"
    )
    fragment_params = parse_qs(parsed_dest.fragment)
    handoff_code = fragment_params["code"][0]

    # Verify Set-Cookie header includes SameSite=none and Secure for cross-site fetch.
    set_cookie_headers = cb_resp.headers.get_list("set-cookie")
    access_cookie_header = next(
        h for h in set_cookie_headers if h.startswith("access_token=")
    )
    assert "SameSite=none" in access_cookie_header or "samesite=none" in access_cookie_header.lower()
    assert "; Secure" in access_cookie_header or "; secure" in access_cookie_header.lower()

    # Handoff code MUST NOT authenticate /me directly.
    direct_me = await client.get(
        "/me", headers={"Authorization": f"Bearer {handoff_code}"}
    )
    assert direct_me.status_code == 401

    # Exchanging the handoff code yields a real access token and works on /me.
    ex = await client.post("/auth/oauth/exchange", json={"code": handoff_code})
    assert ex.status_code == 200
    body = ex.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "crosssite@example.com"

    me = await client.get(
        "/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["email"] == "crosssite@example.com"

    # Replaying the exact same handoff code must fail.
    replay = await client.post("/auth/oauth/exchange", json={"code": handoff_code})
    assert replay.status_code == 401

