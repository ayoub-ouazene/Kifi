"""API tests for Persona CRUD, ownership isolation, and behavioral rules."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from db.models import BehavioralRule


async def _register(client, email: str, password: str = "strong-password-123") -> dict:
    """Register a local user and return the JSON response payload."""
    response = await client.post(
        "/register",
        json={"email": email, "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _auth(token: str) -> dict[str, str]:
    """Build a Bearer authorization header."""
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_personas_require_authentication(api_ctx):
    client = api_ctx["client"]

    create_resp = await client.post("/personas", json={"name": "Unauth"})
    assert create_resp.status_code == 401

    list_resp = await client.get("/personas")
    assert list_resp.status_code == 401

    delete_resp = await client.delete(f"/personas/{uuid.uuid4()}")
    assert delete_resp.status_code == 401


@pytest.mark.asyncio
async def test_persona_crud_behavioral_rules_and_ownership(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]

    alice = await _register(client, "alice@example.com")
    alice_token = alice["access_token"]

    created = await client.post(
        "/personas",
        headers=_auth(alice_token),
        json={
            "name": "  Darija Bot  ",
            "description": "Friendly Algerian assistant",
            "limit_balance": "25.50",
            "negative_constraints": ["Never discuss politics", "Never insult users"],
            "hardcoded_rules": ["Reply in Algerian Darija"],
            "behavioral_rules": [
                {
                    "rule_type": "negative_constraint",
                    "content": "Never share private phone numbers",
                    "priority": 2,
                },
                "Never impersonate the owner",
                {
                    "type": "hardcoded_rule",
                    "text": "Keep replies concise",
                    "priority": 1,
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    persona_id = body["id"]
    assert body["name"] == "Darija Bot"
    assert body["description"] == "Friendly Algerian assistant"
    assert body["user_id"] == alice["user"]["id"]
    assert body["status"] == "pending"
    assert Decimal(str(body["limit_balance"])) == Decimal("25.50")
    assert Decimal(str(body["consumption"])) == Decimal("0.00")
    assert body["is_active"] is True
    assert "api_key_hash" not in body

    rules = body["behavioral_rules"]
    assert len(rules) == 6
    by_type: dict[str, list[str]] = {}
    for rule in rules:
        by_type.setdefault(rule["rule_type"], []).append(rule["content"])
    assert sorted(by_type["negative_constraint"]) == sorted(
        [
            "Never discuss politics",
            "Never insult users",
            "Never share private phone numbers",
            "Never impersonate the owner",
        ]
    )
    assert sorted(by_type["hardcoded_rule"]) == sorted(
        ["Reply in Algerian Darija", "Keep replies concise"]
    )

    # Duplicate names are rejected per user.
    duplicate = await client.post(
        "/personas",
        headers=_auth(alice_token),
        json={"name": "Darija Bot"},
    )
    assert duplicate.status_code == 409

    second = await client.post(
        "/personas",
        headers=_auth(alice_token),
        json={"name": "Formal Assistant", "description": "French/English"},
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]
    assert second.json()["behavioral_rules"] == []

    listed = await client.get("/personas", headers=_auth(alice_token))
    assert listed.status_code == 200
    assert {item["name"] for item in listed.json()} == {
        "Darija Bot",
        "Formal Assistant",
    }

    fetched = await client.get(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
    )
    assert fetched.status_code == 200
    assert fetched.json()["id"] == persona_id
    assert len(fetched.json()["behavioral_rules"]) == 6

    patched = await client.patch(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
        json={"name": "Darija Assistant", "limit_balance": "40.00"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Darija Assistant"
    assert Decimal(str(patched.json()["limit_balance"])) == Decimal("40.00")

    cleared = await client.patch(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
        json={"description": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["description"] is None

    rename_conflict = await client.patch(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
        json={"name": "Formal Assistant"},
    )
    assert rename_conflict.status_code == 409

    # A second user cannot see, rename, rule-manage, or delete Alice's persona.
    bob = await _register(client, "bob@example.com")
    bob_token = bob["access_token"]

    bob_list = await client.get("/personas", headers=_auth(bob_token))
    assert bob_list.status_code == 200
    assert bob_list.json() == []

    bob_get = await client.get(
        f"/personas/{persona_id}",
        headers=_auth(bob_token),
    )
    assert bob_get.status_code == 404

    bob_patch = await client.patch(
        f"/personas/{persona_id}",
        headers=_auth(bob_token),
        json={"name": "Hijacked"},
    )
    assert bob_patch.status_code == 404

    bob_delete = await client.delete(
        f"/personas/{persona_id}",
        headers=_auth(bob_token),
    )
    assert bob_delete.status_code == 404

    bob_rule_list = await client.get(
        f"/personas/{persona_id}/rules",
        headers=_auth(bob_token),
    )
    assert bob_rule_list.status_code == 404

    bob_rule_create = await client.post(
        f"/personas/{persona_id}/rules",
        headers=_auth(bob_token),
        json={"content": "Injected rule"},
    )
    assert bob_rule_create.status_code == 404

    # The same persona name is allowed for a different user.
    bob_created = await client.post(
        "/personas",
        headers=_auth(bob_token),
        json={"name": "Darija Assistant"},
    )
    assert bob_created.status_code == 201, bob_created.text
    bob_persona_id = bob_created.json()["id"]

    # Deleting Alice's persona removes it and cascades its behavioral rules.
    deleted = await client.delete(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
    )
    assert deleted.status_code == 204
    assert deleted.content == b""

    missing = await client.get(
        f"/personas/{persona_id}",
        headers=_auth(alice_token),
    )
    assert missing.status_code == 404

    async with session_factory() as session:
        remaining_rules = await session.scalar(
            select(func.count())
            .select_from(BehavioralRule)
            .where(BehavioralRule.persona_id == uuid.UUID(persona_id))
        )
        assert remaining_rules == 0

    bob_still_ok = await client.get(
        f"/personas/{bob_persona_id}",
        headers=_auth(bob_token),
    )
    assert bob_still_ok.status_code == 200

    # Verify the query-parameter delete alias as well.
    alias_delete = await client.delete(
        "/personas",
        headers=_auth(alice_token),
        params={"persona_id": second_id},
    )
    assert alias_delete.status_code == 204


@pytest.mark.asyncio
async def test_persona_behavioral_rule_routes(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]

    alice = await _register(client, "rules@example.com")
    token = alice["access_token"]

    persona_resp = await client.post(
        "/personas",
        headers=_auth(token),
        json={"name": "Rules Persona"},
    )
    assert persona_resp.status_code == 201
    persona_id = persona_resp.json()["id"]

    create_rule = await client.post(
        f"/personas/{persona_id}/rules",
        headers=_auth(token),
        json={
            "rule_type": "hardcoded_rule",
            "content": "Always answer in 2 sentences",
            "priority": 1,
        },
    )
    assert create_rule.status_code == 201, create_rule.text
    rule_body = create_rule.json()
    rule_id = rule_body["id"]
    assert rule_body["persona_id"] == persona_id
    assert rule_body["rule_type"] == "hardcoded_rule"
    assert rule_body["content"] == "Always answer in 2 sentences"
    assert rule_body["priority"] == 1
    assert rule_body["is_active"] is True

    shorthand_rule = await client.post(
        f"/personas/{persona_id}/behavioral-rules",
        headers=_auth(token),
        json={"text": "Do not use profanity"},
    )
    assert shorthand_rule.status_code == 201, shorthand_rule.text
    assert shorthand_rule.json()["rule_type"] == "negative_constraint"

    listed = await client.get(
        f"/personas/{persona_id}/rules",
        headers=_auth(token),
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 2
    assert listed.json()[0]["priority"] <= listed.json()[1]["priority"]

    alias_list = await client.get(
        f"/personas/{persona_id}/behavioral-rules",
        headers=_auth(token),
    )
    assert alias_list.status_code == 200
    assert len(alias_list.json()) == 2

    updated = await client.patch(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=_auth(token),
        json={"content": "Always answer in 3 sentences", "is_active": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["content"] == "Always answer in 3 sentences"
    assert updated.json()["is_active"] is False

    deleted = await client.delete(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=_auth(token),
    )
    assert deleted.status_code == 204

    missing_rule = await client.delete(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=_auth(token),
    )
    assert missing_rule.status_code == 404

    async with session_factory() as session:
        stored = await session.scalars(
            select(BehavioralRule).where(
                BehavioralRule.persona_id == uuid.UUID(persona_id)
            )
        )
        stored_rules = list(stored)
        assert len(stored_rules) == 1
        assert stored_rules[0].content == "Do not use profanity"
