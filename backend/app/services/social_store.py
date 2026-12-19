"""Encrypted social-credential persistence in PostgreSQL (social_connections)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.security import EncryptionError, decrypt_secret, encrypt_secret
from db.models import SocialConnection, SocialConnectionStatus, SocialProvider


class SocialConnectionNotFoundError(Exception):
    """Raised when a user has no active connected Telegram or Reddit credentials."""


def _ensure_utc(dt: datetime | None) -> datetime | None:
    """Attach UTC timezone to naive datetimes returned by SQLite in tests."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def _find_connection(
    session: AsyncSession,
    user_id: uuid.UUID,
    provider: SocialProvider,
    external_user_id: str | None = None,
) -> SocialConnection | None:
    """Return a matching SocialConnection row for *user_id* and *provider*."""
    stmt = select(SocialConnection).where(
        SocialConnection.user_id == user_id,
        SocialConnection.provider == provider,
    )
    if external_user_id is not None:
        stmt = stmt.where(SocialConnection.external_user_id == external_user_id)
    else:
        stmt = stmt.where(SocialConnection.status == SocialConnectionStatus.active)
    stmt = stmt.order_by(SocialConnection.updated_at.desc())
    return await session.scalar(stmt)


async def mark_social_connection_status(
    session: AsyncSession,
    user_id: uuid.UUID,
    provider: SocialProvider,
    status: SocialConnectionStatus,
) -> None:
    """Mark a user's active social connection as expired/revoked and clear secrets.

    Args:
        session: Active async SQLAlchemy session.
        user_id: Internal Kifi user UUID.
        provider: Social platform provider enum.
        status: Target lifecycle status (e.g., ``expired`` or ``revoked``).
    """
    stmt = select(SocialConnection).where(
        SocialConnection.user_id == user_id,
        SocialConnection.provider == provider,
        SocialConnection.status == SocialConnectionStatus.active,
    )
    connections = (await session.scalars(stmt)).all()
    if not connections:
        return
    for conn in connections:
        conn.status = status
        conn.encrypted_session_string = None
        conn.encrypted_access_token = None
        conn.encrypted_refresh_token = None
    await session.commit()


async def save_telegram_connection(
    session: AsyncSession,
    encryption_key: str,
    user_id: uuid.UUID,
    session_string: str,
    user_info: dict[str, Any],
) -> SocialConnection:
    """Encrypt and persist a user's Telegram ``StringSession`` in PostgreSQL.

    Args:
        session: Active async SQLAlchemy session.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.
        session_string: Authenticated Telethon ``StringSession``.
        user_info: Non-secret Telegram account metadata (must include ``id``).

    Returns:
        Persisted :class:`~db.models.SocialConnection`.
    """
    external_user_id = str(user_info["id"])
    external_username = user_info.get("username") or user_info.get("first_name")
    encrypted_session = encrypt_secret(session_string, encryption_key)

    conn = await _find_connection(
        session,
        user_id,
        SocialProvider.telegram,
        external_user_id=external_user_id,
    )
    if conn is None:
        conn = SocialConnection(
            user_id=user_id,
            provider=SocialProvider.telegram,
            external_user_id=external_user_id,
            external_username=external_username,
            encrypted_session_string=encrypted_session,
            status=SocialConnectionStatus.active,
        )
        session.add(conn)
    else:
        conn.external_username = external_username
        conn.encrypted_session_string = encrypted_session
        conn.status = SocialConnectionStatus.active
        conn.updated_at = datetime.now(UTC)

    await session.commit()
    await session.refresh(conn)
    return conn


async def load_telegram_session(
    session: AsyncSession,
    encryption_key: str,
    user_id: uuid.UUID,
) -> tuple[str, dict[str, Any]]:
    """Load and decrypt a user's active Telegram ``StringSession`` from PostgreSQL.

    Args:
        session: Active async SQLAlchemy session.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.

    Returns:
        Tuple of ``(session_string, user_info)``.

    Raises:
        SocialConnectionNotFoundError: If no active Telegram connection exists
            or decryption fails.
    """
    conn = await _find_connection(session, user_id, SocialProvider.telegram)
    if conn is None or not conn.encrypted_session_string:
        raise SocialConnectionNotFoundError(
            "Telegram account is not connected. Please connect Telegram again."
        )
    try:
        session_string = decrypt_secret(conn.encrypted_session_string, encryption_key)
    except EncryptionError as exc:
        raise SocialConnectionNotFoundError(
            "Stored Telegram credentials could not be read. Please reconnect Telegram."
        ) from exc

    return session_string, {
        "id": conn.external_user_id,
        "username": conn.external_username,
    }


async def save_reddit_connection(
    session: AsyncSession,
    encryption_key: str,
    user_id: uuid.UUID,
    tokens: dict[str, Any],
    profile: dict[str, Any],
) -> SocialConnection:
    """Encrypt and persist a user's Reddit OAuth2 tokens and profile in PostgreSQL.

    Args:
        session: Active async SQLAlchemy session.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.
        tokens: Token dictionary returned by ``exchange_reddit_code`` or
            ``refresh_reddit_token``.
        profile: Reddit profile dictionary with ``id`` and ``name``.

    Returns:
        Persisted :class:`~db.models.SocialConnection`.
    """
    external_user_id = str(profile["id"])
    external_username = profile.get("name")
    expires_in = int(tokens.get("expires_in", 3600))
    expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)

    encrypted_access = encrypt_secret(tokens["access_token"], encryption_key)
    refresh_token = tokens.get("refresh_token")
    encrypted_refresh = (
        encrypt_secret(refresh_token, encryption_key) if refresh_token else None
    )
    granted_scope = str(tokens.get("scope") or "")

    conn = await _find_connection(
        session,
        user_id,
        SocialProvider.reddit,
        external_user_id=external_user_id,
    )
    if conn is None:
        conn = SocialConnection(
            user_id=user_id,
            provider=SocialProvider.reddit,
            external_user_id=external_user_id,
            external_username=external_username,
            encrypted_access_token=encrypted_access,
            encrypted_refresh_token=encrypted_refresh,
            token_expires_at=expires_at,
            granted_scope=granted_scope,
            status=SocialConnectionStatus.active,
        )
        session.add(conn)
    else:
        conn.external_username = external_username
        conn.encrypted_access_token = encrypted_access
        if encrypted_refresh is not None:
            conn.encrypted_refresh_token = encrypted_refresh
        conn.token_expires_at = expires_at
        conn.granted_scope = granted_scope
        conn.status = SocialConnectionStatus.active
        conn.updated_at = datetime.now(UTC)

    await session.commit()
    await session.refresh(conn)
    return conn


async def load_reddit_connection(
    session: AsyncSession,
    encryption_key: str,
    user_id: uuid.UUID,
) -> dict[str, Any]:
    """Load and decrypt a user's active Reddit tokens and profile from PostgreSQL.

    Args:
        session: Active async SQLAlchemy session.
        encryption_key: Fernet key from environment variables.
        user_id: Internal Kifi user UUID.

    Returns:
        Dictionary containing ``access_token``, ``refresh_token``, ``expires_at``,
        ``scope``, and ``profile``.

    Raises:
        SocialConnectionNotFoundError: If no active Reddit connection exists
            or decryption fails.
    """
    conn = await _find_connection(session, user_id, SocialProvider.reddit)
    if conn is None or not conn.encrypted_access_token:
        raise SocialConnectionNotFoundError(
            "Reddit account is not connected. Please connect Reddit again."
        )
    try:
        access_token = decrypt_secret(conn.encrypted_access_token, encryption_key)
        refresh_token = (
            decrypt_secret(conn.encrypted_refresh_token, encryption_key)
            if conn.encrypted_refresh_token
            else None
        )
    except EncryptionError as exc:
        raise SocialConnectionNotFoundError(
            "Stored Reddit credentials could not be read. Please reconnect Reddit."
        ) from exc

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": _ensure_utc(conn.token_expires_at) or datetime.now(UTC),
        "scope": conn.granted_scope or "",
        "profile": {
            "id": conn.external_user_id,
            "name": conn.external_username,
        },
    }
