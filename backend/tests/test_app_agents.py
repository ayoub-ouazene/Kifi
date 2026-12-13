import asyncio
import hashlib
import json
import uuid
from decimal import Decimal
from http import HTTPStatus

import pytest
import websockets
from websockets.asyncio.server import ServerConnection
from websockets.http11 import Request, Response

from app.dependencies import get_rag_bridge
from db.models import Persona, PersonaStatus
from rag_bridge import RAGWebSocketBridge


async def _register_user(client, email: str) -> tuple[dict[str, str], uuid.UUID]:
    resp = await client.post(
        "/register",
        json={"email": email, "password": "strong-password-123"},
    )
    assert resp.status_code == 201
    data = resp.json()
    return (
        {"Authorization": f"Bearer {data['access_token']}"},
        uuid.UUID(data["user"]["id"]),
    )


async def _create_persona(
    session_factory,
    *,
    user_id: uuid.UUID,
    name: str = "My Darija Twin",
    status: PersonaStatus = PersonaStatus.ready,
    is_active: bool = True,
    api_key: str | None = None,
    limit_balance: Decimal = Decimal("0.00"),
    consumption: Decimal = Decimal("0.00"),
) -> Persona:
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest() if api_key else None
    persona = Persona(
        user_id=user_id,
        name=name,
        status=status,
        is_active=is_active,
        api_key_hash=key_hash,
        limit_balance=limit_balance,
        consumption=consumption,
    )
    async with session_factory() as session:
        session.add(persona)
        await session.commit()
        await session.refresh(persona)
    return persona


def _auth_process_request(expected_token: str):
    def _process_request(
        connection: ServerConnection, request: Request
    ) -> Response | None:
        if request.headers.get("Authorization") != f"Bearer {expected_token}":
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        return None

    return _process_request


@pytest.mark.asyncio
async def test_generate_reply_single_message_with_api_key_and_message_parts(api_ctx):
    client = api_ctx["client"]
    app = api_ctx["app"]
    _, user_id = await _register_user(client, "dev1@example.com")
    raw_api_key = "kifi_live_secret_key_123"
    persona = await _create_persona(
        api_ctx["session_factory"], user_id=user_id, api_key=raw_api_key
    )

    seen_requests: list[dict] = []

    async def handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            seen_requests.append(req)
            rid = req["request_id"]
            # Emit part_index out of order to verify sorting
            await websocket.send(
                json.dumps(
                    {
                        "type": "message_part",
                        "request_id": rid,
                        "text": "Ghedwa nchlh nahdro f la fac",
                        "part_index": 1,
                    }
                )
            )
            await websocket.send(
                json.dumps(
                    {
                        "type": "message_part",
                        "request_id": rid,
                        "text": "Wlh rani chweya m9iyo9 doka",
                        "part_index": 0,
                    }
                )
            )
            await websocket.send(
                json.dumps(
                    {
                        "type": "done",
                        "request_id": rid,
                        "tokens_used": 54,
                        "confidence": 0.94,
                    }
                )
            )

    async with websockets.serve(
        handler, "127.0.0.1", 0, process_request=_auth_process_request("ws-secret")
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="ws-secret",
        ) as bridge:
            app.dependency_overrides[get_rag_bridge] = lambda: bridge
            resp = await client.post(
                f"/api/v1/agents/{persona.id}/generate-reply",
                headers={"X-API-Key": raw_api_key},
                json={"message": "Wesh khoya, win rak?"},
            )

    assert resp.status_code == 200
    body = resp.json()
    assert body["persona_id"] == str(persona.id)
    assert body["confidence_score"] == 0.94
    assert body["escalated"] is False
    assert body["escalation_reason"] is None
    assert body["tokens_used"] == 54
    assert body["messages_to_send"] == [
        "Wlh rani chweya m9iyo9 doka",
        "Ghedwa nchlh nahdro f la fac",
    ]
    assert seen_requests[0]["user_id"] == str(user_id)
    assert seen_requests[0]["persona_id"] == str(persona.id)
    assert seen_requests[0]["mode"] == "live_reply"


@pytest.mark.asyncio
async def test_generate_reply_debounces_burst_messages_and_splits_token_stream(api_ctx):
    client = api_ctx["client"]
    app = api_ctx["app"]
    headers, user_id = await _register_user(client, "dev2@example.com")
    persona = await _create_persona(api_ctx["session_factory"], user_id=user_id)

    seen_history: list[list[dict]] = []

    async def handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            seen_history.append(req["conversation_history"])
            rid = req["request_id"]
            for chunk in ["Salam!\n\n", "Labas hamdoullah"]:
                await websocket.send(
                    json.dumps({"type": "token", "request_id": rid, "chunk": chunk})
                )
            await websocket.send(
                json.dumps(
                    {
                        "type": "done",
                        "request_id": rid,
                        "tokens_used": 21,
                        "confidence": 0.88,
                    }
                )
            )

    async with websockets.serve(
        handler, "127.0.0.1", 0, process_request=_auth_process_request("ws-secret")
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="ws-secret",
        ) as bridge:
            app.dependency_overrides[get_rag_bridge] = lambda: bridge
            resp = await client.post(
                f"/api/v1/agents/{persona.id}/generate-reply",
                headers=headers,
                json={
                    "messages": [
                        {
                            "sender": "Karim",
                            "text": "Salam",
                            "timestamp": "2026-12-12T10:00:00Z",
                        },
                        {
                            "sender": "Karim",
                            "text": "Wach rak?",
                            "timestamp": "2026-12-12T10:01:00Z",
                        },
                        {
                            "sender": "Karim",
                            "text": "Doka win?",
                            "timestamp": "2026-12-12T10:10:00Z",
                        },
                    ]
                },
            )

    assert resp.status_code == 200
    assert resp.json()["messages_to_send"] == ["Salam!", "Labas hamdoullah"]
    # First two messages (60s apart) debounced; third (9 min later) kept separate
    assert len(seen_history[0]) == 2
    assert seen_history[0][0]["text"] == "Salam\nWach rak?"
    assert seen_history[0][1]["text"] == "Doka win?"


@pytest.mark.asyncio
async def test_generate_reply_handles_escalation(api_ctx):
    client = api_ctx["client"]
    app = api_ctx["app"]
    headers, user_id = await _register_user(client, "esc@example.com")
    persona = await _create_persona(api_ctx["session_factory"], user_id=user_id)

    async def handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            await websocket.send(
                json.dumps(
                    {
                        "type": "escalate",
                        "request_id": req["request_id"],
                        "reason": "Financial transfer inquiry (< 0.60 confidence)",
                        "confidence": 0.41,
                    }
                )
            )

    async with websockets.serve(
        handler, "127.0.0.1", 0, process_request=_auth_process_request("ws-secret")
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="ws-secret",
        ) as bridge:
            app.dependency_overrides[get_rag_bridge] = lambda: bridge
            resp = await client.post(
                f"/api/v1/agents/{persona.id}/generate-reply",
                headers=headers,
                json={"message": "Send me your CCP number"},
            )

    assert resp.status_code == 200
    assert resp.json() == {
        "persona_id": str(persona.id),
        "request_id": resp.json()["request_id"],
        "confidence_score": 0.41,
        "escalated": True,
        "escalation_reason": "Financial transfer inquiry (< 0.60 confidence)",
        "messages_to_send": [],
        "tokens_used": 0,
    }


@pytest.mark.asyncio
async def test_generate_reply_authorization_validation_and_state_errors(api_ctx):
    client = api_ctx["client"]
    headers_owner, owner_id = await _register_user(client, "owner@example.com")
    headers_other, _ = await _register_user(client, "other@example.com")

    ready_persona = await _create_persona(
        api_ctx["session_factory"],
        user_id=owner_id,
        name="Ready",
        api_key="valid-key",
    )
    pending_persona = await _create_persona(
        api_ctx["session_factory"],
        user_id=owner_id,
        name="Pending",
        status=PersonaStatus.pending,
    )
    inactive_persona = await _create_persona(
        api_ctx["session_factory"],
        user_id=owner_id,
        name="Inactive",
        is_active=False,
    )
    capped_persona = await _create_persona(
        api_ctx["session_factory"],
        user_id=owner_id,
        name="Capped",
        limit_balance=Decimal("100.00"),
        consumption=Decimal("100.00"),
    )

    # Empty / whitespace payload -> 422
    bad_payload = await client.post(
        f"/api/v1/agents/{ready_persona.id}/generate-reply",
        headers=headers_owner,
        json={"message": "   "},
    )
    assert bad_payload.status_code == 422

    # Unauthenticated -> 401
    no_auth = await client.post(
        f"/api/v1/agents/{ready_persona.id}/generate-reply",
        json={"message": "hi"},
    )
    assert no_auth.status_code == 401

    # Wrong X-API-Key -> 401
    bad_key = await client.post(
        f"/api/v1/agents/{ready_persona.id}/generate-reply",
        headers={"X-API-Key": "wrong-key"},
        json={"message": "hi"},
    )
    assert bad_key.status_code == 401

    # Other user JWT -> 403
    wrong_owner = await client.post(
        f"/api/v1/agents/{ready_persona.id}/generate-reply",
        headers=headers_other,
        json={"message": "hi"},
    )
    assert wrong_owner.status_code == 403

    # Unknown persona -> 404
    missing = await client.post(
        f"/api/v1/agents/{uuid.uuid4()}/generate-reply",
        headers=headers_owner,
        json={"message": "hi"},
    )
    assert missing.status_code == 404

    # Pending persona -> 409
    not_ready = await client.post(
        f"/api/v1/agents/{pending_persona.id}/generate-reply",
        headers=headers_owner,
        json={"message": "hi"},
    )
    assert not_ready.status_code == 409

    # Inactive persona -> 403
    inactive = await client.post(
        f"/api/v1/agents/{inactive_persona.id}/generate-reply",
        headers=headers_owner,
        json={"message": "hi"},
    )
    assert inactive.status_code == 403

    # Quota exceeded -> 402
    capped = await client.post(
        f"/api/v1/agents/{capped_persona.id}/generate-reply",
        headers=headers_owner,
        json={"message": "hi"},
    )
    assert capped.status_code == 402


@pytest.mark.asyncio
async def test_generate_reply_upstream_error_and_unavailable_mapping(api_ctx):
    client = api_ctx["client"]
    app = api_ctx["app"]
    headers, user_id = await _register_user(client, "err@example.com")
    persona = await _create_persona(api_ctx["session_factory"], user_id=user_id)

    # Unconfigured bridge (missing RAG_WS_API_KEY) -> 503
    app.dependency_overrides[get_rag_bridge] = lambda: RAGWebSocketBridge(
        ws_url="ws://127.0.0.1:1/ws/inference",
        api_key="",
    )
    unavail = await client.post(
        f"/api/v1/agents/{persona.id}/generate-reply",
        headers=headers,
        json={"message": "Salam"},
    )
    assert unavail.status_code == 503

    async def error_handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            if req["conversation_history"][0]["text"] == "stall":
                await asyncio.sleep(0.5)
                return
            await websocket.send(
                json.dumps(
                    {
                        "type": "error",
                        "request_id": req["request_id"],
                        "code": "COLLECTION_MISSING",
                        "message": "Qdrant collection missing",
                    }
                )
            )

    async with websockets.serve(
        error_handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("ws-secret"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="ws-secret",
        ) as bridge:
            app.dependency_overrides[get_rag_bridge] = lambda: bridge
            err_resp = await client.post(
                f"/api/v1/agents/{persona.id}/generate-reply",
                headers=headers,
                json={"message": "trigger-error"},
            )
            assert err_resp.status_code == 502
            assert "COLLECTION_MISSING" in err_resp.json()["detail"]
