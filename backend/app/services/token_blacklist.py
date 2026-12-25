"""JWT access-token revocation backed by the shared Redis/in-memory state store.

Each issued access token carries a unique ``jti`` claim. Revoking a token writes
a short-lived marker under ``jwt:blacklist:jti:<jti>`` with a TTL equal to the
token's remaining lifetime, so Redis expires entries automatically once the JWT
would have expired anyway. Legacy tokens without a ``jti`` fall back to a
SHA-256 digest of the raw token string.
"""

import hashlib
import math
from datetime import UTC, datetime

from app.config import Settings
from app.services.security import (
    DecodedAccessToken,
    decode_access_token_payload,
)
from app.services.state_store import StateStore

TOKEN_BLACKLIST_PREFIX = "jwt:blacklist:"


def _blacklist_key(decoded: DecodedAccessToken, token: str) -> str:
    """Build the state-store key identifying a revoked token.

    Args:
        decoded: Validated claims for *token*.
        token: Raw encoded JWT string used as fallback when ``jti`` is absent.

    Returns:
        Namespaced key safe for Redis and the in-memory test store.
    """
    if decoded.jti:
        return f"{TOKEN_BLACKLIST_PREFIX}jti:{decoded.jti}"
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"{TOKEN_BLACKLIST_PREFIX}tok:{digest}"


def _remaining_ttl_seconds(decoded: DecodedAccessToken) -> int:
    """Return the blacklist entry TTL in whole seconds, rounded up.

    Args:
        decoded: Validated claims for the token being revoked.

    Returns:
        Positive number of seconds until the token expires.
    """
    remaining = (decoded.expires_at - datetime.now(UTC)).total_seconds()
    return max(1, math.ceil(remaining))


async def revoke_access_token(
    state_store: StateStore,
    token: str,
    settings: Settings,
) -> DecodedAccessToken:
    """Blacklist a valid JWT access token until its natural expiration.

    Args:
        state_store: Shared Redis or in-memory state store.
        token: Encoded JWT bearer/cookie string.
        settings: Application settings used to verify the token signature.

    Returns:
        Validated claims of the revoked token.

    Raises:
        TokenValidationError: If the token is invalid, expired, or not configured.
    """
    decoded = decode_access_token_payload(token, settings)
    ttl_seconds = _remaining_ttl_seconds(decoded)
    await state_store.set_json(
        _blacklist_key(decoded, token),
        {
            "sub": str(decoded.user_id),
            "jti": decoded.jti,
            "revoked_at": datetime.now(UTC).isoformat(),
            "expires_at": decoded.expires_at.isoformat(),
        },
        ttl_seconds=ttl_seconds,
    )
    return decoded


async def is_access_token_revoked(
    state_store: StateStore,
    token: str,
    settings: Settings,
    *,
    decoded: DecodedAccessToken | None = None,
) -> bool:
    """Check whether a JWT access token has been blacklisted.

    Args:
        state_store: Shared Redis or in-memory state store.
        token: Encoded JWT bearer/cookie string.
        settings: Application settings used to verify the token signature.
        decoded: Optional pre-validated claims to avoid decoding twice.

    Returns:
        ``True`` if a non-expired blacklist marker exists for the token.

    Raises:
        TokenValidationError: If *decoded* is omitted and the token is invalid.
    """
    claims = decoded or decode_access_token_payload(token, settings)
    return await state_store.get_json(_blacklist_key(claims, token)) is not None
