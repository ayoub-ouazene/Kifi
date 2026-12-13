import asyncio
import json
from http import HTTPStatus

import pytest
import websockets
from websockets.asyncio.server import ServerConnection
from websockets.http11 import Request, Response

from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    RAGBridgeConfigError,
    RAGBridgeConnectionError,
    RAGBridgeProtocolError,
    RAGBridgeTimeoutError,
    RAGWebSocketBridge,
    TokenEvent,
)
from rag_bridge.config import RAGBridgeConfig


def _make_request(
    *,
    request_id: str | None = None,
    mode: str = "live_reply",
    text: str = "Wesh rak khoya, cv?",
) -> InferenceRequest:
    kwargs = {
        "user_id": "user-1",
        "persona_id": "persona-1",
        "contact_id": "contact-1",
        "mode": mode,
        "conversation_history": [
            {"sender": "friend", "text": text, "timestamp": "2026-12-06T08:00:00Z"}
        ],
    }
    if request_id is not None:
        kwargs["request_id"] = request_id
    return InferenceRequest(**kwargs)


def _auth_process_request(expected_token: str):
    def _process_request(
        connection: ServerConnection, request: Request
    ) -> Response | None:
        if request.path != "/ws/inference":
            return connection.respond(HTTPStatus.NOT_FOUND, "Not Found\n")
        if request.headers.get("Authorization") != f"Bearer {expected_token}":
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        return None

    return _process_request


def test_missing_or_invalid_config_raises(monkeypatch):
    monkeypatch.delenv("RAG_WS_API_KEY", raising=False)
    monkeypatch.setattr(
        "rag_bridge.client.settings", RAGBridgeConfig(rag_ws_api_key=None)
    )
    bridge = RAGWebSocketBridge()
    with pytest.raises(RAGBridgeConfigError):
        bridge._resolve_credentials()

    bad_url_bridge = RAGWebSocketBridge(
        ws_url="http://localhost:8001", api_key="secret"
    )
    with pytest.raises(RAGBridgeConfigError):
        bad_url_bridge._resolve_credentials()


@pytest.mark.asyncio
async def test_auth_rejection_raises_connection_error():
    async def handler(websocket: ServerConnection) -> None:
        async for _ in websocket:
            pass

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("expected-secret"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        bridge = RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="wrong-secret",
        )
        with pytest.raises(RAGBridgeConnectionError):
            await bridge.connect()


@pytest.mark.asyncio
async def test_stream_darija_tokens_message_parts_and_done():
    seen_headers: list[str | None] = []

    async def handler(websocket: ServerConnection) -> None:
        seen_headers.append(websocket.request.headers.get("Authorization"))
        async for raw in websocket:
            req = json.loads(raw)
            rid = req["request_id"]
            frames = [
                {"type": "token", "request_id": rid, "chunk": "Wlh "},
                {"type": "token", "request_id": rid, "chunk": "cv hamdoullah"},
                {
                    "type": "message_part",
                    "request_id": rid,
                    "text": "Wlh cv hamdoullah khoya",
                    "part_index": 0,
                },
                {
                    "type": "message_part",
                    "request_id": rid,
                    "text": "Ghedwa nchlh nahdro",
                    "part_index": 1,
                },
                {
                    "type": "done",
                    "request_id": rid,
                    "tokens_used": 42,
                    "confidence": 0.94,
                },
            ]
            for frame in frames:
                await websocket.send(json.dumps(frame))

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("test-key"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        req = _make_request()
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-key",
        ) as bridge:
            events = [ev async for ev in bridge.stream_inference(req)]

    assert seen_headers == ["Bearer test-key"]
    assert isinstance(events[0], TokenEvent)
    assert events[0].chunk == "Wlh "
    assert isinstance(events[2], MessagePartEvent)
    assert events[2].part_index == 0
    assert isinstance(events[3], MessagePartEvent)
    assert events[3].text == "Ghedwa nchlh nahdro"
    assert isinstance(events[-1], DoneEvent)
    assert events[-1].tokens_used == 42
    assert events[-1].confidence == 0.94
    assert bridge._pending == {}


@pytest.mark.asyncio
async def test_stream_escalate_event_terminates_cleanly():
    async def handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            await websocket.send(
                json.dumps(
                    {
                        "type": "escalate",
                        "request_id": req["request_id"],
                        "reason": "Financial inquiry with low retrieval confidence",
                        "confidence": 0.42,
                    }
                )
            )

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("test-key"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-key",
        ) as bridge:
            events = [ev async for ev in bridge.stream_inference(_make_request())]
            assert bridge._pending == {}

    assert len(events) == 1
    assert isinstance(events[0], EscalateEvent)
    assert events[0].confidence == 0.42
    assert "Financial" in events[0].reason


@pytest.mark.asyncio
async def test_concurrent_multiplexing_isolates_requests():
    async def handler(websocket: ServerConnection) -> None:
        received: dict[str, str] = {}
        for _ in range(2):
            req = json.loads(await websocket.recv())
            received[req["request_id"]] = req["conversation_history"][0]["text"]

        ids = list(received.keys())
        r1, r2 = ids[0], ids[1]
        # Interleave responses out of order across both request_ids
        interleaved = [
            {"type": "token", "request_id": r2, "chunk": f"{received[r2]}:p1"},
            {"type": "token", "request_id": r1, "chunk": f"{received[r1]}:p1"},
            {"type": "token", "request_id": r2, "chunk": f"{received[r2]}:p2"},
            {"type": "done", "request_id": r1, "tokens_used": 10, "confidence": 0.9},
            {"type": "done", "request_id": r2, "tokens_used": 20, "confidence": 0.85},
        ]
        for frame in interleaved:
            await websocket.send(json.dumps(frame))
            await asyncio.sleep(0.01)

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("test-key"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        req_a = _make_request(request_id="req-alpha", text="alpha")
        req_b = _make_request(request_id="req-beta", text="beta")

        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-key",
        ) as bridge:

            async def collect(req: InferenceRequest):
                return [ev async for ev in bridge.stream_inference(req)]

            res_a, res_b = await asyncio.gather(collect(req_a), collect(req_b))
            assert bridge._pending == {}

    assert [e.request_id for e in res_a] == ["req-alpha", "req-alpha"]
    assert res_a[0].chunk == "alpha:p1"
    assert res_a[1].tokens_used == 10

    assert [e.request_id for e in res_b] == ["req-beta", "req-beta", "req-beta"]
    assert [e.chunk for e in res_b[:2]] == ["beta:p1", "beta:p2"]
    assert res_b[2].tokens_used == 20


@pytest.mark.asyncio
async def test_timeout_and_protocol_and_error_events():
    async def handler(websocket: ServerConnection) -> None:
        async for raw in websocket:
            req = json.loads(raw)
            rid = req["request_id"]
            if rid == "req-timeout":
                await asyncio.sleep(0.5)
            elif rid == "req-bad-frame":
                await websocket.send(json.dumps({"type": "token", "request_id": rid}))
            elif rid == "req-error":
                await websocket.send(
                    json.dumps(
                        {
                            "type": "error",
                            "request_id": rid,
                            "code": "PERSONA_NOT_FOUND",
                            "message": "Unknown persona",
                        }
                    )
                )

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("test-key"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        async with RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-key",
        ) as bridge:
            with pytest.raises(RAGBridgeTimeoutError):
                async for _ in bridge.stream_inference(
                    _make_request(request_id="req-timeout"), timeout=0.05
                ):
                    pass
            assert bridge._pending == {}

            with pytest.raises(RAGBridgeProtocolError):
                async for _ in bridge.stream_inference(
                    _make_request(request_id="req-bad-frame"), timeout=1.0
                ):
                    pass
            assert bridge._pending == {}

            err_events = [
                ev
                async for ev in bridge.stream_inference(
                    _make_request(request_id="req-error"), timeout=1.0
                )
            ]
            assert len(err_events) == 1
            assert isinstance(err_events[0], ErrorEvent)
            assert err_events[0].code == "PERSONA_NOT_FOUND"


@pytest.mark.asyncio
async def test_auto_reconnect_after_server_drop_and_clean_disconnect():
    connection_count = 0

    async def handler(websocket: ServerConnection) -> None:
        nonlocal connection_count
        connection_count += 1
        current_conn = connection_count
        async for raw in websocket:
            req = json.loads(raw)
            rid = req["request_id"]
            if current_conn == 1:
                await websocket.close(code=1011, reason="simulated drop")
                return
            await websocket.send(
                json.dumps(
                    {
                        "type": "done",
                        "request_id": rid,
                        "tokens_used": 7,
                        "confidence": 0.8,
                    }
                )
            )

    async with websockets.serve(
        handler,
        "127.0.0.1",
        0,
        process_request=_auth_process_request("test-key"),
    ) as server:
        port = server.sockets[0].getsockname()[1]
        bridge = RAGWebSocketBridge(
            ws_url=f"ws://127.0.0.1:{port}/ws/inference",
            api_key="test-key",
            reconnect_base_delay=0.05,
            reconnect_max_delay=0.2,
            ping_interval=10.0,
            ping_timeout=10.0,
        )
        await bridge.connect()
        try:
            with pytest.raises(RAGBridgeConnectionError):
                async for _ in bridge.stream_inference(
                    _make_request(request_id="drop-1"), timeout=2.0
                ):
                    pass

            for _ in range(20):
                if bridge.is_connected and connection_count >= 2:
                    break
                await asyncio.sleep(0.05)

            assert bridge.is_connected
            events = [
                ev
                async for ev in bridge.stream_inference(
                    _make_request(request_id="after-reconnect"), timeout=2.0
                )
            ]
            assert len(events) == 1
            assert isinstance(events[0], DoneEvent)
            assert events[0].tokens_used == 7
        finally:
            await bridge.disconnect()

        assert not bridge.is_connected
        assert bridge._listener_task is None
