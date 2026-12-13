"""Interactive terminal script to test RAGWebSocketBridge in real time."""

import argparse
import asyncio
import json
import os
from http import HTTPStatus

import websockets
from websockets.asyncio.server import ServerConnection
from websockets.http11 import Request, Response

from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    RAGWebSocketBridge,
    TokenEvent,
)
from rag_bridge.config import settings


def _resolve_ws_settings(
    ws_url: str | None,
    api_key: str | None,
) -> tuple[str, str]:
    """Resolve WebSocket URL and API key for local real-time terminal testing."""
    resolved_url = ws_url or os.getenv("RAG_WS_URL") or settings.rag_ws_url
    resolved_key = (
        api_key
        or os.getenv("RAG_WS_API_KEY")
        or settings.rag_ws_api_key
        or "dev-secret"
    )
    return resolved_url, resolved_key


async def run_mock_server(host: str, port: int, path: str, api_key: str) -> None:
    """Run a local mock RAG WebSocket server with simulated streaming latency."""

    def process_request(
        connection: ServerConnection, request: Request
    ) -> Response | None:
        if request.path != path:
            return connection.respond(HTTPStatus.NOT_FOUND, "Not Found\n")
        if request.headers.get("Authorization") != f"Bearer {api_key}":
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
        return None

    async def handler(websocket: ServerConnection) -> None:
        print(f"[mock-rag] Backend connected ({websocket.remote_address})")
        try:
            async for raw in websocket:
                req = json.loads(raw)
                rid = req["request_id"]
                last_text = (req.get("conversation_history") or [{}])[-1].get(
                    "text", ""
                )
                print(
                    f"[mock-rag] Received request_id={rid} mode={req['mode']} text={last_text!r}"
                )

                if "money" in last_text.lower() or "ccp" in last_text.lower():
                    await asyncio.sleep(0.25)
                    await websocket.send(
                        json.dumps(
                            {
                                "type": "escalate",
                                "request_id": rid,
                                "reason": "Financial inquiry detected; escalating to user",
                                "confidence": 0.45,
                            }
                        )
                    )
                    continue

                chunks = [
                    "Wlh ",
                    "rani ",
                    "chweya ",
                    "m9iyo9 ",
                    "doka, ",
                    "ghedwa ",
                    "nahdro!",
                ]
                for chunk in chunks:
                    await asyncio.sleep(0.15)
                    await websocket.send(
                        json.dumps({"type": "token", "request_id": rid, "chunk": chunk})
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
                await asyncio.sleep(0.15)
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
                            "type": "done",
                            "request_id": rid,
                            "tokens_used": 64,
                            "confidence": 0.93,
                        }
                    )
                )
        finally:
            print("[mock-rag] Backend disconnected")

    print(f"[mock-rag] Listening on ws://{host}:{port}{path} (Bearer {api_key})")
    print("[mock-rag] Press Ctrl+C to stop.")
    async with websockets.serve(handler, host, port, process_request=process_request):
        await asyncio.Future()


async def run_interactive_client(ws_url: str, api_key: str, mode: str) -> None:
    """Connect RAGWebSocketBridge and stream replies interactively in the terminal."""
    print(f"[client] Connecting to {ws_url} ...")
    async with RAGWebSocketBridge(ws_url=ws_url, api_key=api_key) as bridge:
        print("[client] Connected! Type a message (or 'exit' to quit).")
        print("[client] Tip: include 'money' or 'ccp' to simulate an escalate event.\n")
        while True:
            user_text = await asyncio.to_thread(input, "Friend > ")
            user_text = user_text.strip()
            if not user_text or user_text.lower() in {"exit", "quit"}:
                break

            req = InferenceRequest(
                user_id="user-local",
                persona_id="persona-local",
                contact_id="contact-local",
                mode=mode,
                conversation_history=[
                    {
                        "sender": "Friend",
                        "text": user_text,
                        "timestamp": "2026-12-06T10:00:00Z",
                    }
                ],
                metadata={"platform": "cli"},
            )

            print("Kifi (stream) > ", end="", flush=True)
            async for event in bridge.stream_inference(req, timeout=30.0):
                if isinstance(event, TokenEvent):
                    print(event.chunk, end="", flush=True)
                elif isinstance(event, MessagePartEvent):
                    print(f"\n  [part {event.part_index}] {event.text}", flush=True)
                elif isinstance(event, EscalateEvent):
                    print(
                        f"\n  [ESCALATE] confidence={event.confidence} reason={event.reason}",
                        flush=True,
                    )
                elif isinstance(event, ErrorEvent):
                    print(f"\n  [ERROR] {event.code}: {event.message}", flush=True)
                elif isinstance(event, DoneEvent):
                    print(
                        f"\n  [DONE] tokens={event.tokens_used} confidence={event.confidence}\n",
                        flush=True,
                    )


async def main() -> None:
    """Parse CLI arguments and launch mock server or interactive streaming client."""
    parser = argparse.ArgumentParser(
        description="Test RAGWebSocketBridge in real time from the terminal."
    )
    sub = parser.add_subparsers(dest="role", required=True)

    srv = sub.add_parser("server", help="Start a local mock /ws/inference server.")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8001)
    srv.add_argument("--path", default="/ws/inference")
    srv.add_argument("--api-key", default=None)

    cli = sub.add_parser("client", help="Start an interactive streaming client.")
    cli.add_argument("--url", default=None)
    cli.add_argument("--api-key", default=None)
    cli.add_argument(
        "--mode",
        choices=["playground", "live_reply", "summarize"],
        default="playground",
    )

    args = parser.parse_args()
    ws_url, api_key = _resolve_ws_settings(
        getattr(args, "url", None),
        args.api_key,
    )

    if args.role == "server":
        await run_mock_server(args.host, args.port, args.path, api_key)
    else:
        await run_interactive_client(ws_url, api_key, args.mode)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
