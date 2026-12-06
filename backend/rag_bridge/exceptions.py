"""Exception types raised by the standalone RAG WebSocket bridge."""


class RAGBridgeError(Exception):
    """Base exception for all RAG WebSocket bridge failures.

    Args:
        message: Human-readable description of the bridge failure.
    """


class RAGBridgeConfigError(RAGBridgeError):
    """Raised when required RAG WebSocket configuration values are missing or invalid."""


class RAGBridgeConnectionError(RAGBridgeError):
    """Raised when the WebSocket connection cannot be established or drops mid-stream."""


class RAGBridgeTimeoutError(RAGBridgeError):
    """Raised when a streaming inference request exceeds its allowed timeout."""


class RAGBridgeProtocolError(RAGBridgeError):
    """Raised when an incoming WebSocket frame fails JSON or schema validation."""
