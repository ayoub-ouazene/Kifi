import json
from datetime import UTC, datetime
from http import HTTPStatus
from types import SimpleNamespace

import pytest
import websockets
from websockets.asyncio.server import ServerConnection
from websockets.http11 import Request, Response

from integrations import telegram
from rag_bridge import DoneEvent, InferenceRequest, MessagePartEvent, RAGWebSocketBridge


@pytest.mark.asyncio
async def test_telegram_history_flows_to_rag_websocket_bridge(monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_ID", "123456")
    monkeypatch.setenv("TELEGRAM_API_HASH", "test-telegram-hash")

    ts1 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    ts2 = datetime(2026, 12, 9, 10, 1, tzinfo=UTC)

    class FakeSession:
        def save(self) -> str:
            return "auth-session"

    class FakeClient:
        session = FakeSession()

        async def connect(self) -> None:
            return None

        async def disconnect(self) -> None:
            return None

        async def is_user_authorized(self) -> bool:
            return True

        async def iter_dialogs(self, limit: int = 100):
            yield SimpleNamespace(
                id=555, name="Karim", is_group=False, is_user=True, unread_count=1
            )

        async def iter_messages(self, chat_id: int, limit: int = 500):
            assert chat_id == 555
            yield SimpleNamespace(
                id=2, sender_id=555, out=False, raw_text="Wach rak?", date=ts2
            )
            yield SimpleNamespace(
                id=1, sender_id=1, out=True, raw_text="Salam Karim", date=ts1
            )

    monkeypatch.setattr(
        telegram.TelegramBridge, "_create_client", lambda self, s=None: FakeClient()
    )

    dialogs = await telegram.list_telegram_dialogs("auth-session", limit=10)
    assert dialogs[0]["chat_id"] == 555
    assert dialogs[0]["is_user"] is True

    raw_history = await telegram.fetch_telegram_history(
        "auth-session", chat_id=555, limit=50
    )
    # Chronological turns adapted for InferenceRequest.conversation_history
    turns = [
        {
            "sender": "me" if msg["is_me"] else dialogs[0]["name"],
            "text": msg["text"],
            "timestamp": msg["timestamp"],
        }
        for msg in sorted(raw_history, key=lambda m: m["id"])
    ]
    assert turns == [
        {"sender": "me", "text": "Salam Karim", "timestamp": ts1.isoformat()},
        {"sender": "Karim", "text": "Wach rak?", "timestamp": ts2.isoformat()},
    ]

    def process_request(
        connection: ServerConnection, request: Request
    ) -> Response | None:
        if request.headers.get("Authorization") != "Bearer test-secret":
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        return None

    async def rag_handler(websocket: ServerConnection) -> None:
        req = json.loads(await websocket.recv())
        assert req["conversation_history"] == turns
        rid = req["request_id"]
        await websocket.send(
            json.dumps(
                {
                    "type": "message_part",
                    "request_id": rid,
                    "text": "Hamdoullah khoya, rani mli7",
                    "part_index": 0,
                }
            )
        )
        await websocket.send(
            json.dumps(
                {
                    "type": "done",
                    "request_id": rid,
                    "tokens_used": 28,
                    "confidence": 0.95,
                }
            )
        )

    async with websockets.serve(
        rag_handler, "127.0.0.1", 0, process_request=process_request
    ) as server:
        port = server.sockets[0].getsockname()[1]
        req = InferenceRequest(
            user_id="user-1",
            persona_id="persona-1",
            contact_id=str(dialogs[0]["chat_id"]),
            mode="live_reply",
            conversation_history=turns,
            metadata={"platform": "telegram"},
        )
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-secret",
        ) as bridge:
            events = [ev async for ev in bridge.stream_inference(req)]

    assert isinstance(events[0], MessagePartEvent)
    assert events[0].text == "Hamdoullah khoya, rani mli7"
    assert isinstance(events[1], DoneEvent)
    assert events[1].confidence == 0.95
