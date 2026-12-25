"""API tests for Persona CRUD, ownership isolation, and behavioral rules."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from db.models import BehavioralRule, Persona, PersonaStatus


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


@pytest.mark.asyncio
async def test_persona_validation_error_paths_and_update_delete(api_ctx):
    client = api_ctx["client"]

    alice = await _register(client, "persona-errors@example.com")
    headers = _auth(alice["access_token"])

    first = await client.post("/personas", headers=headers, json={"name": "First"})
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    second = await client.post("/personas", headers=headers, json={"name": "Second"})
    assert second.status_code == 201, second.text

    # POST validation failures -> 422.
    invalid_creates = (
        {"name": "   "},
        {"name": "x" * 256},
        {"limit_balance": "-1.00"},
        {"limit_balance": "1.234"},
        {"negative_constraints": ["   "]},
        {"behavioral_rules": ["   "]},
        {"behavioral_rules": [{"content": "   "}]},
        {"behavioral_rules": [{"rule_type": "invalid", "content": "rule"}]},
    )
    for payload in invalid_creates:
        response = await client.post("/personas", headers=headers, json=payload)
        assert response.status_code == 422, (payload, response.text)

    # Missing persona -> 404 on GET/PATCH/DELETE and the query delete alias.
    missing_id = str(uuid.uuid4())
    missing_get = await client.get(f"/personas/{missing_id}", headers=headers)
    assert missing_get.status_code == 404
    missing_patch = await client.patch(
        f"/personas/{missing_id}",
        headers=headers,
        json={"name": "Renamed"},
    )
    assert missing_patch.status_code == 404
    missing_delete = await client.delete(f"/personas/{missing_id}", headers=headers)
    assert missing_delete.status_code == 404
    missing_alias_delete = await client.delete(
        "/personas",
        headers=headers,
        params={"persona_id": missing_id},
    )
    assert missing_alias_delete.status_code == 404

    # PATCH validation failures, including explicit null for required fields.
    invalid_patches = (
        {"name": "   "},
        {"name": None},
        {"limit_balance": "-1.00"},
        {"limit_balance": None},
        {"is_active": None},
    )
    for payload in invalid_patches:
        response = await client.patch(
            f"/personas/{first_id}",
            headers=headers,
            json=payload,
        )
        assert response.status_code == 422, (payload, response.text)

    # A user cannot self-promote a pending persona to ready via PATCH.
    status_patch = await client.patch(
        f"/personas/{first_id}",
        headers=headers,
        json={"status": "ready"},
    )
    assert status_patch.status_code == 200, status_patch.text
    assert status_patch.json()["status"] == "pending"

    # The indexing readiness gate still blocks inference for that persona.
    not_ready = await client.post(
        f"/api/v1/agents/{first_id}/generate-reply",
        headers=headers,
        json={"message": "hello"},
    )
    assert not_ready.status_code == 409

    # Rename conflict -> 409; keeping the same name is a valid no-op.
    conflict = await client.patch(
        f"/personas/{first_id}",
        headers=headers,
        json={"name": "Second"},
    )
    assert conflict.status_code == 409
    same_name = await client.patch(
        f"/personas/{first_id}",
        headers=headers,
        json={"name": "First"},
    )
    assert same_name.status_code == 200

    updated = await client.patch(
        f"/personas/{first_id}",
        headers=headers,
        json={
            "description": "Updated description",
            "limit_balance": "75.25",
            "is_active": False,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] == "Updated description"
    assert Decimal(str(updated.json()["limit_balance"])) == Decimal("75.25")
    assert updated.json()["is_active"] is False

    cleared = await client.patch(
        f"/personas/{first_id}",
        headers=headers,
        json={"description": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["description"] is None

    deleted = await client.delete(f"/personas/{first_id}", headers=headers)
    assert deleted.status_code == 204
    deleted_get = await client.get(f"/personas/{first_id}", headers=headers)
    assert deleted_get.status_code == 404
    repeat_delete = await client.delete(f"/personas/{first_id}", headers=headers)
    assert repeat_delete.status_code == 404


@pytest.mark.asyncio
async def test_behavioral_rule_validation_and_error_paths(api_ctx):
    client = api_ctx["client"]

    alice = await _register(client, "rule-errors@example.com")
    headers = _auth(alice["access_token"])

    persona = await client.post(
        "/personas",
        headers=headers,
        json={"name": "Rule Errors"},
    )
    assert persona.status_code == 201, persona.text
    persona_id = persona.json()["id"]

    rule = await client.post(
        f"/personas/{persona_id}/rules",
        headers=headers,
        json={"content": "Original rule", "priority": 5},
    )
    assert rule.status_code == 201, rule.text
    rule_id = rule.json()["id"]

    # Rule creation validation failures -> 422.
    invalid_creates = (
        {"content": "   "},
        {"content": None},
        {"priority": -1},
        {"priority": 10001},
        {"rule_type": "invalid"},
    )
    for payload in invalid_creates:
        response = await client.post(
            f"/personas/{persona_id}/rules",
            headers=headers,
            json=payload,
        )
        assert response.status_code == 422, (payload, response.text)

    missing_persona_id = str(uuid.uuid4())
    missing_rule_id = str(uuid.uuid4())

    missing_persona_list = await client.get(
        f"/personas/{missing_persona_id}/rules",
        headers=headers,
    )
    assert missing_persona_list.status_code == 404
    missing_persona_create = await client.post(
        f"/personas/{missing_persona_id}/rules",
        headers=headers,
        json={"content": "Orphan rule"},
    )
    assert missing_persona_create.status_code == 404
    missing_persona_patch = await client.patch(
        f"/personas/{missing_persona_id}/rules/{rule_id}",
        headers=headers,
        json={"content": "Updated"},
    )
    assert missing_persona_patch.status_code == 404
    missing_persona_delete = await client.delete(
        f"/personas/{missing_persona_id}/rules/{rule_id}",
        headers=headers,
    )
    assert missing_persona_delete.status_code == 404
    missing_rule_patch = await client.patch(
        f"/personas/{persona_id}/rules/{missing_rule_id}",
        headers=headers,
        json={"content": "Updated"},
    )
    assert missing_rule_patch.status_code == 404
    missing_rule_delete = await client.delete(
        f"/personas/{persona_id}/rules/{missing_rule_id}",
        headers=headers,
    )
    assert missing_rule_delete.status_code == 404

    # Rule PATCH validation failures, including explicit null content.
    invalid_patches = (
        {"content": "   "},
        {"content": None},
        {"priority": None},
        {"priority": -1},
        {"rule_type": None},
        {"rule_type": "invalid"},
        {"is_active": None},
    )
    for payload in invalid_patches:
        response = await client.patch(
            f"/personas/{persona_id}/rules/{rule_id}",
            headers=headers,
            json=payload,
        )
        assert response.status_code == 422, (payload, response.text)

    updated = await client.patch(
        f"/personas/{persona_id}/behavioral-rules/{rule_id}",
        headers=headers,
        json={
            "rule_type": "hardcoded_rule",
            "content": "  Updated rule  ",
            "priority": 2,
            "is_active": False,
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["rule_type"] == "hardcoded_rule"
    assert body["content"] == "Updated rule"
    assert body["priority"] == 2
    assert body["is_active"] is False

    # Another user cannot PATCH or DELETE Alice's rule.
    bob = await _register(client, "rule-errors-bob@example.com")
    bob_headers = _auth(bob["access_token"])
    bob_patch = await client.patch(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=bob_headers,
        json={"content": "Hijacked"},
    )
    assert bob_patch.status_code == 404
    bob_delete = await client.delete(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=bob_headers,
    )
    assert bob_delete.status_code == 404

    deleted = await client.delete(
        f"/personas/{persona_id}/behavioral-rules/{rule_id}",
        headers=headers,
    )
    assert deleted.status_code == 204
    missing_after_delete = await client.patch(
        f"/personas/{persona_id}/rules/{rule_id}",
        headers=headers,
        json={"content": "Gone"},
    )
    assert missing_after_delete.status_code == 404


@pytest.mark.asyncio
async def test_persona_limit_balance_is_a_hard_cap(api_ctx):
    client = api_ctx["client"]
    session_factory = api_ctx["session_factory"]

    alice = await _register(client, "hard-cap@example.com")
    headers = _auth(alice["access_token"])

    created = await client.post(
        "/personas",
        headers=headers,
        json={"name": "Hard Cap", "limit_balance": "100.00"},
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]

    # Simulate metered usage of 60.00 DZD and a ready persona.
    async with session_factory() as session:
        persona = await session.get(Persona, uuid.UUID(persona_id))
        assert persona is not None
        persona.consumption = Decimal("60.00")
        persona.status = PersonaStatus.ready
        await session.commit()

    # The limit can never be lowered below already-accrued consumption.
    too_low = await client.patch(
        f"/personas/{persona_id}",
        headers=headers,
        json={"limit_balance": "50.00"},
    )
    assert too_low.status_code == 422
    assert "consumption" in too_low.json()["detail"].lower()

    fetched = await client.get(f"/personas/{persona_id}", headers=headers)
    assert fetched.status_code == 200
    assert Decimal(str(fetched.json()["limit_balance"])) == Decimal("100.00")
    assert Decimal(str(fetched.json()["consumption"])) == Decimal("60.00")

    # Lowering to exactly the accrued consumption is valid and closes the cap.
    at_cap = await client.patch(
        f"/personas/{persona_id}",
        headers=headers,
        json={"limit_balance": "60.00"},
    )
    assert at_cap.status_code == 200, at_cap.text
    assert Decimal(str(at_cap.json()["limit_balance"])) == Decimal("60.00")

    blocked = await client.post(
        f"/api/v1/agents/{persona_id}/generate-reply",
        headers=headers,
        json={"message": "hello"},
    )
    assert blocked.status_code == 402
