"""Public API for the standalone Backend <-> RAG WebSocket bridge."""

from .client import RAGWebSocketBridge
from .config import DEFAULT_RAG_WS_URL, RAGBridgeConfig, settings
from .exceptions import (
    RAGBridgeConfigError,
    RAGBridgeConnectionError,
    RAGBridgeError,
    RAGBridgeProtocolError,
    RAGBridgeTimeoutError,
)
from .schemas import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    StreamEvent,
    TokenEvent,
)

__all__ = [
    "DEFAULT_RAG_WS_URL",
    "DoneEvent",
    "ErrorEvent",
    "EscalateEvent",
    "InferenceRequest",
    "MessagePartEvent",
    "RAGBridgeConfig",
    "RAGBridgeConfigError",
    "RAGBridgeConnectionError",
    "RAGBridgeError",
    "RAGBridgeProtocolError",
    "RAGBridgeTimeoutError",
    "RAGWebSocketBridge",
    "StreamEvent",
    "TokenEvent",
    "settings",
]
