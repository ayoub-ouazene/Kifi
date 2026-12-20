"""Encrypted social-credential persistence in Redis (zero DB schema changes)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.security import EncryptionError, decrypt_secret, encrypt_secret
from app.services.state_store import StateStore


class SocialConnectionNotFoundError(Exception):
    """Raised when a user has no valid connected Telegram or Reddit credentials."""


def _telegram_key(user_id: uuid.UUID) -> str:
    return f"social:telegram:{user_id}"


def _reddit_key(user_id: uuid.UUID) -> str:
    return f"social:reddit:{user_id}"


async def save_telegram_connection(
    store: StateStore,
    encryption_key: str,
    user_id: uuid.UUID,
    session_string: str,
    user_info: dict[str, Any],
) -> None:
    """Encrypt and persist a user's Telegram ``StringSession`` in Redis.

    Args:
        store: Redis-backed state store.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.
        session_string: Authenticated Telethon ``StringSession``.
        user_info: Non-secret Telegram account metadata.
    """
    payload = {
        "encrypted_session_string": encrypt_secret(session_string, encryption_key),
        "user_info": user_info,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    await store.set_json(_telegram_key(user_id), payload)


async def load_telegram_session(
    store: StateStore,
    encryption_key: str,
    user_id: uuid.UUID,
) -> tuple[str, dict[str, Any]]:
    """Load and decrypt a user's Telegram ``StringSession`` from Redis.

    Args:
        store: Redis-backed state store.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.

    Returns:
        Tuple of ``(session_string, user_info)``.

    Raises:
        SocialConnectionNotFoundError: If no Telegram session exists or it cannot be decrypted.
    """
    data = await store.get_json(_telegram_key(user_id))
    if not data or not data.get("encrypted_session_string"):
        raise SocialConnectionNotFoundError(
            "Telegram account is not connected. Please connect Telegram again."
        )
    try:
        session_string = decrypt_secret(
            data["encrypted_session_string"], encryption_key
        )
    except EncryptionError as exc:
        raise SocialConnectionNotFoundError(
            "Stored Telegram credentials could not be read. Please reconnect Telegram."
        ) from exc
    return session_string, data.get("user_info") or {}


async def save_reddit_connection(
    store: StateStore,
    encryption_key: str,
    user_id: uuid.UUID,
    tokens: dict[str, Any],
    profile: dict[str, Any],
) -> None:
    """Encrypt and persist a user's Reddit OAuth2 tokens and profile in Redis.

    Args:
        store: Redis-backed state store.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.
        tokens: Token dictionary returned by ``exchange_reddit_code`` or ``refresh_reddit_token``.
        profile: Reddit profile dictionary with ``id`` and ``name``.
    """
    expires_in = int(tokens.get("expires_in", 3600))
    expires_at = (datetime.now(UTC) + timedelta(seconds=expires_in)).isoformat()
    refresh_token = tokens.get("refresh_token")

    payload = {
        "encrypted_access_token": encrypt_secret(
            tokens["access_token"], encryption_key
        ),
        "encrypted_refresh_token": (
            encrypt_secret(refresh_token, encryption_key) if refresh_token else None
        ),
        "expires_at": expires_at,
        "scope": tokens.get("scope", ""),
        "profile": profile,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    await store.set_json(_reddit_key(user_id), payload)


async def load_reddit_connection(
    store: StateStore,
    encryption_key: str,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    """Load and decrypt a user's Reddit tokens and profile from Redis.

    Args:
        store: Redis-backed state store.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.

    Returns:
        Dictionary containing ``access_token``, ``refresh_token``, ``expires_at``,
        ``scope``, and ``profile``.

    Raises:
        SocialConnectionNotFoundError: If no Reddit connection exists or decryption fails.
    """
    data = await store.get_json(_reddit_key(user_id))
    if not data or not data.get("encrypted_access_token"):
        raise SocialConnectionNotFoundError(
            "Reddit account is not connected. Please connect Reddit again."
        )
    try:
        access_token = decrypt_secret(data["encrypted_access_token"], encryption_key)
        encrypted_refresh = data.get("encrypted_refresh_token")
        refresh_token = (
            decrypt_secret(encrypted_refresh, encryption_key)
            if encrypted_refresh
            else None
        )
    except EncryptionError as exc:
        raise SocialConnectionNotFoundError(
            "Stored Reddit credentials could not be read. Please reconnect Reddit."
        ) from exc

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": datetime.fromisoformat(data["expires_at"]),
        "scope": data.get("scope", ""),
        "profile": data.get("profile") or {},
    }
