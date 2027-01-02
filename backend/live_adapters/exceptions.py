"""Exception types raised by the standalone live social adapters."""


class LiveAdapterError(Exception):
    """Base exception for all live social adapter failures.

    Args:
        message: Human-readable description of the adapter failure.
    """


class WebhookVerificationError(LiveAdapterError):
    """Raised when Meta's GET webhook subscription challenge fails validation."""


class WebhookSignatureError(LiveAdapterError):
    """Raised when an incoming webhook ``X-Hub-Signature-256`` header is invalid."""


class MetaChannelOAuthError(LiveAdapterError):
    """Raised when Meta channel OAuth, asset discovery, or webhook subscription fails."""


class PlatformDeliveryError(LiveAdapterError):
    """Raised when delivering an outbound reply to a social platform fails."""


class MessagingWindowExpiredError(PlatformDeliveryError):
    """Raised when Meta rejects delivery because the 24-hour messaging window closed."""


class UnsupportedPlatformError(LiveAdapterError):
    """Raised when no outbound sender or parser is registered for a platform."""


class RateLimitedError(LiveAdapterError):
    """Raised when an upstream platform enforces rate limiting (e.g., 429/FloodWait).

    Args:
        message: Human-readable description of the rate limit.
        retry_after: Suggested wait duration in seconds, if provided.
    """

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        """Initialize a rate-limit error with optional retry delay."""
        super().__init__(message)
        self.retry_after = retry_after
