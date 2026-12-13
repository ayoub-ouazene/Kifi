"""Async multiplexed WebSocket client bridging the FastAPI backend and RAG server."""

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import AsyncGenerator
from typing import Self

import websockets
from pydantic import ValidationError
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, WebSocketException

from .config import DEFAULT_RAG_WS_URL, settings
from .exceptions import (
    RAGBridgeConfigError,
    RAGBridgeConnectionError,
    RAGBridgeError,
    RAGBridgeProtocolError,
    RAGBridgeTimeoutError,
)
from .schemas import STREAM_EVENT_ADAPTER, InferenceRequest, StreamEvent

logger = logging.getLogger(__name__)

_TERMINAL_EVENT_TYPES = frozenset({"done", "escalate", "error"})


class RAGWebSocketBridge:
    """Async multiplexed WebSocket bridge between the backend and the RAG engine.

    Maintains a single persistent WebSocket connection with protocol heartbeats,
    exponential-backoff reconnection, and ``request_id``-based multiplexing so
    concurrent ``stream_inference`` calls never mix frames.

    Args:
        ws_url: Target RAG WebSocket URL. Defaults to ``RAG_WS_URL`` env var or
            ``ws://localhost:8001/ws/inference``.
        api_key: Bearer secret sent in ``Authorization`` during the handshake.
            Defaults to ``RAG_WS_API_KEY`` env var.
        ping_interval: Seconds between WebSocket keep-alive pings.
        ping_timeout: Seconds to wait for a pong before treating the link as dead.
        reconnect_base_delay: Initial exponential backoff delay in seconds.
        reconnect_max_delay: Maximum exponential backoff delay in seconds.
        max_reconnect_attempts: Optional cap on consecutive reconnect attempts
            (``None`` retries indefinitely until ``disconnect()``).
    """

    def __init__(
        self,
        ws_url: str | None = None,
        api_key: str | None = None,
        *,
        ping_interval: float = settings.ping_interval,
        ping_timeout: float = settings.ping_timeout,
        reconnect_base_delay: float = settings.reconnect_base_delay,
        reconnect_max_delay: float = settings.reconnect_max_delay,
        max_reconnect_attempts: int | None = None,
    ) -> None:
        """Initialize the WebSocket bridge configuration and internal state.

        Args:
            ws_url: Optional RAG WebSocket URL override.
            api_key: Optional RAG WebSocket bearer API key override.
            ping_interval: Seconds between keep-alive pings.
            ping_timeout: Seconds to wait for pong responses.
            reconnect_base_delay: Initial reconnect backoff in seconds.
            reconnect_max_delay: Maximum reconnect backoff in seconds.
            max_reconnect_attempts: Optional maximum consecutive reconnect retries.
        """
        self._explicit_ws_url = ws_url
        self._explicit_api_key = api_key
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.reconnect_base_delay = reconnect_base_delay
        self.reconnect_max_delay = reconnect_max_delay
        self.max_reconnect_attempts = max_reconnect_attempts

        self._ws: ClientConnection | None = None
        self._listener_task: asyncio.Task[None] | None = None
        self._connected_event = asyncio.Event()
        self._connect_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()
        self._closing = False
        self._pending: dict[str, asyncio.Queue[StreamEvent | BaseException]] = {}

    @property
    def is_connected(self) -> bool:
        """Return ``True`` when the underlying WebSocket connection is active."""
        return self._ws is not None and self._connected_event.is_set()

    def _resolve_credentials(self) -> tuple[str, str]:
        """Resolve and validate ``ws_url`` and ``api_key`` from args, env, or config.

        Returns:
            Tuple of ``(ws_url, api_key)``.

        Raises:
            RAGBridgeConfigError: If ``ws_url`` is invalid or ``api_key`` is missing.
        """
        ws_url = (
            self._explicit_ws_url
            or os.getenv("RAG_WS_URL")
            or settings.rag_ws_url
            or DEFAULT_RAG_WS_URL
        )
        api_key = (
            self._explicit_api_key
            or os.getenv("RAG_WS_API_KEY")
            or settings.rag_ws_api_key
        )
        if not ws_url or not ws_url.startswith(("ws://", "wss://")):
            raise RAGBridgeConfigError(
                f"RAG_WS_URL must be a valid ws:// or wss:// URL, got {ws_url!r}"
            )
        if not api_key:
            raise RAGBridgeConfigError(
                "RAG_WS_API_KEY must be configured before connecting"
            )
        return ws_url, api_key

    async def _open_connection(self, ws_url: str, api_key: str) -> ClientConnection:
        """Open a single WebSocket client connection with Bearer auth and heartbeats.

        Args:
            ws_url: Target WebSocket URI.
            api_key: Bearer secret sent in the ``Authorization`` header.

        Returns:
            Connected ``ClientConnection`` instance.
        """
        return await websockets.connect(
            ws_url,
            additional_headers={"Authorization": f"Bearer {api_key}"},
            ping_interval=self.ping_interval,
            ping_timeout=self.ping_timeout,
        )

    async def connect(self) -> None:
        """Establish the WebSocket connection and start the background listener task.

        Raises:
            RAGBridgeConfigError: If ``RAG_WS_URL`` or ``RAG_WS_API_KEY`` is invalid/missing.
            RAGBridgeConnectionError: If the initial handshake fails or is rejected.
        """
        async with self._connect_lock:
            if self._listener_task is not None and not self._listener_task.done():
                return

            ws_url, api_key = self._resolve_credentials()
            self._closing = False

            try:
                self._ws = await self._open_connection(ws_url, api_key)
            except (OSError, WebSocketException) as exc:
                self._ws = None
                self._connected_event.clear()
                raise RAGBridgeConnectionError(
                    f"Failed to connect to RAG WebSocket at {ws_url}: {exc}"
                ) from exc

            self._connected_event.set()
            self._listener_task = asyncio.create_task(
                self._listen_loop(ws_url, api_key),
                name="rag-ws-bridge-listener",
            )

    async def disconnect(self) -> None:
        """Gracefully stop the background listener, fail pending streams, and close socket."""
        async with self._connect_lock:
            self._closing = True
            self._connected_event.clear()

            task = self._listener_task
            self._listener_task = None
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

            await self._close_active_socket()
            self._fail_pending_streams(
                RAGBridgeConnectionError("RAG WebSocket bridge was disconnected")
            )

    async def __aenter__(self) -> Self:
        """Connect the bridge upon entering an async context manager."""
        await self.connect()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Disconnect the bridge upon exiting an async context manager."""
        await self.disconnect()

    async def _close_active_socket(self) -> None:
        """Close the current WebSocket connection if open."""
        ws = self._ws
        self._ws = None
        if ws is not None:
            with contextlib.suppress(OSError, WebSocketException):
                await ws.close()

    def _fail_pending_streams(self, exc: BaseException) -> None:
        """Push an exception to all active request queues so callers fail fast.

        Args:
            exc: Exception instance delivered to each in-flight stream consumer.
        """
        for queue in self._pending.values():
            queue.put_nowait(exc)

    def _route_raw_frame(self, raw_frame: str | bytes) -> None:
        """Parse, validate, and dispatch an incoming JSON WebSocket frame by ``request_id``.

        Args:
            raw_frame: Raw text or UTF-8 bytes frame received from the RAG server.
        """
        text = raw_frame.decode("utf-8") if isinstance(raw_frame, bytes) else raw_frame
        try:
            event = STREAM_EVENT_ADAPTER.validate_json(text)
        except ValidationError as exc:
            request_id: str | None = None
            with contextlib.suppress(json.JSONDecodeError, TypeError):
                parsed = json.loads(text)
                if isinstance(parsed, dict) and isinstance(
                    parsed.get("request_id"), str
                ):
                    request_id = parsed["request_id"]

            if request_id and request_id in self._pending:
                self._pending[request_id].put_nowait(
                    RAGBridgeProtocolError(
                        f"Invalid stream event for request {request_id}: {exc}"
                    )
                )
            else:
                logger.warning("Ignoring invalid RAG WebSocket frame: %s", exc)
            return

        queue = self._pending.get(event.request_id)
        if queue is not None:
            queue.put_nowait(event)

    async def _listen_loop(self, ws_url: str, api_key: str) -> None:
        """Continuously read incoming frames and reconnect with exponential backoff on drops.

        Args:
            ws_url: Target RAG WebSocket URI.
            api_key: Bearer secret for reconnection handshakes.
        """
        while not self._closing:
            ws = self._ws
            if ws is not None:
                try:
                    async for raw_frame in ws:
                        self._route_raw_frame(raw_frame)
                except asyncio.CancelledError:
                    raise
                except (ConnectionClosed, WebSocketException, OSError) as exc:
                    if not self._closing:
                        logger.warning("RAG WebSocket connection dropped: %s", exc)

            self._connected_event.clear()
            await self._close_active_socket()
            self._fail_pending_streams(
                RAGBridgeConnectionError(
                    "RAG WebSocket connection closed during active stream"
                )
            )

            if self._closing:
                break

            reconnected = await self._reconnect_with_backoff(ws_url, api_key)
            if not reconnected:
                break

    async def _reconnect_with_backoff(self, ws_url: str, api_key: str) -> bool:
        """Attempt reconnection using exponential backoff until connected or stopped.

        Args:
            ws_url: Target RAG WebSocket URI.
            api_key: Bearer secret for the handshake.

        Returns:
            ``True`` if a new connection was established, ``False`` if closing or
            ``max_reconnect_attempts`` was exhausted.
        """
        attempt = 0
        while not self._closing:
            if (
                self.max_reconnect_attempts is not None
                and attempt >= self.max_reconnect_attempts
            ):
                logger.error(
                    "Exceeded max_reconnect_attempts (%s) for %s",
                    self.max_reconnect_attempts,
                    ws_url,
                )
                return False

            delay = min(
                self.reconnect_base_delay * (2**attempt), self.reconnect_max_delay
            )
            await asyncio.sleep(delay)
            if self._closing:
                return False

            try:
                self._ws = await self._open_connection(ws_url, api_key)
            except (OSError, WebSocketException) as exc:
                attempt += 1
                logger.warning(
                    "Reconnect attempt %s failed for %s: %s", attempt, ws_url, exc
                )
                continue

            self._connected_event.set()
            logger.info("Reconnected to RAG WebSocket at %s", ws_url)
            return True

        return False

    async def stream_inference(
        self,
        request: InferenceRequest,
        timeout: float = 30.0,
    ) -> AsyncGenerator[StreamEvent, None]:
        """Send an ``InferenceRequest`` and yield validated ``StreamEvent`` objects.

        Registers an isolated per-``request_id`` queue, transmits the JSON payload,
        yields events until a terminal event (``done``, ``escalate``, or ``error``)
        arrives or ``timeout`` elapses, and always removes the queue on exit.

        Args:
            request: Outgoing ``InferenceRequest`` payload.
            timeout: Total seconds allowed for waiting on connection and stream
                completion before raising ``RAGBridgeTimeoutError``.

        Yields:
            Validated ``StreamEvent`` models matching ``request.request_id``.

        Raises:
            RAGBridgeError: If a stream with the same ``request_id`` is already active.
            RAGBridgeConnectionError: If the bridge is disconnected or drops mid-stream.
            RAGBridgeTimeoutError: If the request does not finish within ``timeout`` seconds.
            RAGBridgeProtocolError: If a malformed frame arrives for this request.
        """
        if request.request_id in self._pending:
            raise RAGBridgeError(
                f"Duplicate in-flight request_id: {request.request_id}"
            )

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout

        if self._listener_task is None or self._listener_task.done():
            await self.connect()

        if not self._connected_event.is_set():
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise RAGBridgeTimeoutError(
                    f"Timed out waiting for RAG WebSocket reconnect for {request.request_id}"
                )
            wait_connected = asyncio.create_task(self._connected_event.wait())
            listener_task = self._listener_task
            wait_tasks: set[asyncio.Task[object]] = {wait_connected}
            if listener_task is not None:
                wait_tasks.add(listener_task)
            done, _ = await asyncio.wait(
                wait_tasks,
                timeout=remaining,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not wait_connected.done():
                wait_connected.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await wait_connected
            if not done:
                raise RAGBridgeTimeoutError(
                    f"Timed out waiting for RAG WebSocket reconnect for {request.request_id}"
                )
            if not self._connected_event.is_set():
                raise RAGBridgeConnectionError(
                    f"RAG WebSocket bridge stopped before reconnecting for {request.request_id}"
                )

        queue: asyncio.Queue[StreamEvent | BaseException] = asyncio.Queue()
        self._pending[request.request_id] = queue
        payload = request.model_dump_json()

        try:
            async with self._send_lock:
                ws = self._ws
                if ws is None:
                    raise RAGBridgeConnectionError("RAG WebSocket is not connected")
                try:
                    await ws.send(payload)
                except (ConnectionClosed, WebSocketException, OSError) as exc:
                    raise RAGBridgeConnectionError(
                        f"Failed to send inference request {request.request_id}: {exc}"
                    ) from exc

            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise RAGBridgeTimeoutError(
                        f"Inference request {request.request_id} timed out after {timeout}s"
                    )
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=remaining)
                except TimeoutError as exc:
                    raise RAGBridgeTimeoutError(
                        f"Inference request {request.request_id} timed out after {timeout}s"
                    ) from exc

                if isinstance(item, BaseException):
                    raise item

                yield item
                if item.type in _TERMINAL_EVENT_TYPES:
                    break
        finally:
            self._pending.pop(request.request_id, None)
