"""Environment-backed configuration helpers for the RAG WebSocket bridge."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()

DEFAULT_RAG_WS_URL = "ws://localhost:8001/ws/inference"


@dataclass(frozen=True)
class RAGBridgeConfig:
    """Configuration settings for connecting to the RAG WebSocket inference server.

    Attributes:
        rag_ws_url: WebSocket endpoint URL for RAG inference.
        rag_ws_api_key: Shared bearer token sent during the WebSocket handshake.
        ping_interval: Seconds between WebSocket protocol keep-alive pings.
        ping_timeout: Seconds to wait for a pong before treating the link as dead.
        reconnect_base_delay: Initial exponential backoff delay in seconds.
        reconnect_max_delay: Maximum exponential backoff delay in seconds.
    """

    rag_ws_url: str = os.getenv("RAG_WS_URL") or DEFAULT_RAG_WS_URL
    rag_ws_api_key: str | None = os.getenv("RAG_WS_API_KEY") or None
    ping_interval: float = 20.0
    ping_timeout: float = 20.0
    reconnect_base_delay: float = 0.5
    reconnect_max_delay: float = 15.0


settings = RAGBridgeConfig()
