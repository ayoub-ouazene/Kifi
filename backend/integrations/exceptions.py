"""Exception types raised by the standalone Telegram and Reddit integrations."""


class IntegrationError(Exception):
    """Base exception for social integration failures.

    Args:
        message: Human-readable description of the integration failure.
    """


class IntegrationConfigError(IntegrationError):
    """Raised when required integration environment variables are missing or invalid."""


class TelegramIntegrationError(IntegrationError):
    """Base exception for Telegram MTProto client and extraction failures."""


class TelegramAuthError(TelegramIntegrationError):
    """Raised when Telegram phone, verification code, or 2FA login fails."""


class TelegramRateLimitError(TelegramIntegrationError):
    """Raised when Telegram enforces a FloodWait delay on an operation.

    Args:
        message: Human-readable description of the rate limit.
        retry_after: Number of seconds Telegram requires waiting, if known.
    """

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        """Initialize a Telegram rate-limit error.

        Args:
            message: Human-readable description of the rate limit.
            retry_after: Number of seconds Telegram requires waiting.
        """
        super().__init__(message)
        self.retry_after = retry_after


class RedditIntegrationError(IntegrationError):
    """Base exception for Reddit OAuth2 and API failures."""


class RedditTokenError(RedditIntegrationError):
    """Raised when Reddit rejects a token exchange or refresh request."""


class RedditAPIError(RedditIntegrationError):
    """Raised when a Reddit API call returns an unexpected error response."""


class RedditRateLimitError(RedditIntegrationError):
    """Raised when Reddit rate limits a request (HTTP 429 or exhausted quota)."""
