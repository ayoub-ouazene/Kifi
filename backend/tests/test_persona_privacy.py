"""API tests for the SCRUM-19 persona privacy and rules router."""

import uuid
from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
from app.config import get_settings
from app.dependencies import get_app_settings, get_db, get_state_store
from app.routers import auth as auth_router
from app.routers import persona_privacy as persona_privacy_router
from app.services.state_store import InMemoryStateStore
from db.models import Base, Persona
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _set_sqlite_pragma(dbapi_conn, _connection_record) -> None:
    """Enable SQLite foreign-key enforcement on every new connection."""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@pytest_asyncio.fixture()
async def privacy_ctx(monkeypatch):
    """Yield an isolated FastAPI app + httpx client mounting persona_privacy."""
    monkeypatch.setenv("JWT_SECRET_KEY", "scrum19-test-jwt-secret-key-32-chars")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    event.listen(engine.sync_engine, "connect", _set_sqlite_pragma)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemoryStateStore()
    settings = get_settings()

    test_app = FastAPI()
    test_app.state.state_store = store
    test_app.include_router(auth_router.router)
    test_app.include_router(persona_privacy_router.router)

    async def override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = override_db
    test_app.dependency_overrides[get_app_settings] = lambda: settings
    test_app.dependency_overrides[get_state_store] = lambda: store

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        yield {"client": client, "session_factory": session_factory}

    await store.close()
    await engine.dispose()


async def _register_and_create_persona(
    client: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    email: str,
    persona_name: str,
) -> tuple[str, str]:
    """Register a user via ``/register`` and create a Persona in the DB."""
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    token = body["access_token"]
    user_id = uuid.UUID(body["user"]["id"])

    async with session_factory() as session:
        persona = Persona(user_id=user_id, name=persona_name)
        session.add(persona)
        await session.commit()
        persona_id = str(persona.id)

    return token, persona_id


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_privacy_and_rules_require_auth(privacy_ctx):
    """Unauthenticated requests to privacy and rules routes return 401."""
    client = privacy_ctx["client"]
    pid = uuid.uuid4()

    assert (await client.get(f"/api/v1/personas/{pid}/privacy")).status_code == 401
    assert (await client.get(f"/api/v1/personas/{pid}/rules")).status_code == 401


@pytest.mark.asyncio
async def test_privacy_get_defaults_and_put_update(privacy_ctx):
    """GET creates default privacy settings if absent; PUT updates all flags."""
    client = privacy_ctx["client"]
    sf = privacy_ctx["session_factory"]
    token, pid = await _register_and_create_persona(
        client, sf, "alice-priv@example.com", "AliceBot"
    )

    get_resp = await client.get(f"/api/v1/personas/{pid}/privacy", headers=_auth(token))
    assert get_resp.status_code == 200
    data = get_resp.json()
    assert data["persona_id"] == pid
    assert data["never_mention_legal_name"] is True
    assert data["never_share_location"] is True
    assert data["never_share_phone_numbers"] is True
    assert data["never_share_links"] is True

    put_resp = await client.put(
        f"/api/v1/personas/{pid}/privacy",
        headers=_auth(token),
        json={
            "never_mention_legal_name": False,
            "never_share_location": True,
            "never_share_phone_numbers": True,
            "never_share_links": False,
        },
    )
    assert put_resp.status_code == 200
    updated = put_resp.json()
    assert updated["never_mention_legal_name"] is False
    assert updated["never_share_links"] is False


@pytest.mark.asyncio
async def test_rules_crud_validation_and_reordering(privacy_ctx):
    """Create, validate, patch, bulk reorder, and delete persona rules."""
    client = privacy_ctx["client"]
    sf = privacy_ctx["session_factory"]
    token, pid = await _register_and_create_persona(
        client, sf, "alice-rules@example.com", "RulesBot"
    )

    # Validation: empty/whitespace-only and >500 chars are rejected with 422.
    assert (
        await client.post(
            f"/api/v1/personas/{pid}/rules",
            headers=_auth(token),
            json={"rule_text": "   "},
        )
    ).status_code == 422
    assert (
        await client.post(
            f"/api/v1/personas/{pid}/rules",
            headers=_auth(token),
            json={"rule_text": "x" * 501},
        )
    ).status_code == 422

    r1 = (
        await client.post(
            f"/api/v1/personas/{pid}/rules",
            headers=_auth(token),
            json={"rule_text": "  Never quote wholesale prices  "},
        )
    ).json()
    r2 = (
        await client.post(
            f"/api/v1/personas/{pid}/rules",
            headers=_auth(token),
            json={
                "rule_text": "Always reply in Darija",
                "rule_type": "hardcoded_rule",
            },
        )
    ).json()

    assert r1["rule_text"] == "Never quote wholesale prices"
    assert r1["position"] == 0
    assert r2["position"] == 1

    # Bulk reorder: swap r2 before r1.
    reordered = await client.put(
        f"/api/v1/personas/{pid}/rules/order",
        headers=_auth(token),
        json={"rule_ids": [r2["id"], r1["id"]]},
    )
    assert reordered.status_code == 200
    items = reordered.json()
    assert [item["id"] for item in items] == [r2["id"], r1["id"]]
    assert [item["position"] for item in items] == [0, 1]

    # Duplicate or incomplete rule_ids in reorder return 422.
    assert (
        await client.put(
            f"/api/v1/personas/{pid}/rules/order",
            headers=_auth(token),
            json={"rule_ids": [r1["id"], r1["id"]]},
        )
    ).status_code == 422
    assert (
        await client.put(
            f"/api/v1/personas/{pid}/rules/order",
            headers=_auth(token),
            json={"rule_ids": [r1["id"]]},
        )
    ).status_code == 422

    # PATCH updates rule_text and is_active.
    patched = await client.patch(
        f"/api/v1/personas/{pid}/rules/{r1['id']}",
        headers=_auth(token),
        json={"rule_text": "  Updated rule  ", "is_active": False},
    )
    assert patched.status_code == 200
    assert patched.json()["rule_text"] == "Updated rule"
    assert patched.json()["is_active"] is False

    # DELETE removes the rule; subsequent DELETE returns 404.
    assert (
        await client.delete(
            f"/api/v1/personas/{pid}/rules/{r1['id']}",
            headers=_auth(token),
        )
    ).status_code == 204
    assert (
        await client.delete(
            f"/api/v1/personas/{pid}/rules/{r1['id']}",
            headers=_auth(token),
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_cross_tenant_isolation_returns_404(privacy_ctx):
    """One user cannot read or modify another user's privacy settings or rules."""
    client = privacy_ctx["client"]
    sf = privacy_ctx["session_factory"]
    alice_token, alice_pid = await _register_and_create_persona(
        client, sf, "owner@example.com", "OwnerBot"
    )
    bob_token, _ = await _register_and_create_persona(
        client, sf, "intruder@example.com", "IntruderBot"
    )

    rule = (
        await client.post(
            f"/api/v1/personas/{alice_pid}/rules",
            headers=_auth(alice_token),
            json={"rule_text": "Owner secret rule"},
        )
    ).json()

    assert (
        await client.get(
            f"/api/v1/personas/{alice_pid}/privacy",
            headers=_auth(bob_token),
        )
    ).status_code == 404
    assert (
        await client.put(
            f"/api/v1/personas/{alice_pid}/privacy",
            headers=_auth(bob_token),
            json={
                "never_mention_legal_name": False,
                "never_share_location": False,
                "never_share_phone_numbers": False,
                "never_share_links": False,
            },
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/personas/{alice_pid}/rules",
            headers=_auth(bob_token),
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/personas/{alice_pid}/rules",
            headers=_auth(bob_token),
            json={"rule_text": "Hijack"},
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/personas/{alice_pid}/rules/{rule['id']}",
            headers=_auth(bob_token),
            json={"rule_text": "Hijack"},
        )
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/v1/personas/{alice_pid}/rules/{rule['id']}",
            headers=_auth(bob_token),
        )
    ).status_code == 404
    assert (
        await client.put(
            f"/api/v1/personas/{alice_pid}/rules/order",
            headers=_auth(bob_token),
            json={"rule_ids": [rule["id"]]},
        )
    ).status_code == 404
