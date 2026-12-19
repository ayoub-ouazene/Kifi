"""User persistence and OAuth account-linking service functions."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.security import hash_password, verify_password
from auth import OAuthUserProfile
from db.models import AuthProvider, User


class UserAlreadyExistsError(Exception):
    """Raised when registering with an email that is already in use."""


class InvalidCredentialsError(Exception):
    """Raised when email/password login fails."""


class InactiveUserError(Exception):
    """Raised when a soft-disabled user attempts to authenticate."""


class EmailConflictError(Exception):
    """Raised when an OAuth email collides with a local or different-provider account."""


def normalize_email(email: str) -> str:
    """Normalize an email address for consistent case-insensitive lookup.

    Args:
        email: Raw email string.

    Returns:
        Trimmed, lowercase email address.
    """
    return email.strip().lower()


async def get_user_by_id(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Fetch a user by primary key UUID.

    Args:
        session: Active async database session.
        user_id: Internal user UUID.

    Returns:
        Matching :class:`~db.models.User` or ``None``.
    """
    return await session.get(User, user_id)


async def register_local_user(
    session: AsyncSession,
    email: str,
    password: str,
) -> User:
    """Create a new local user with an Argon2-hashed password.

    Args:
        session: Active async database session.
        email: User email address.
        password: Raw password to hash with Argon2.

    Returns:
        Newly persisted :class:`~db.models.User`.

    Raises:
        UserAlreadyExistsError: If a user with the normalized email already exists.
    """
    normalized = normalize_email(email)
    existing = await session.scalar(
        select(User).where(func.lower(User.email) == normalized)
    )
    if existing is not None:
        raise UserAlreadyExistsError("An account with this email already exists")

    user = User(
        email=normalized,
        password_hash=hash_password(password),
        auth_provider=AuthProvider.local,
        provider_user_id=None,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise UserAlreadyExistsError(
            "An account with this email already exists"
        ) from exc
    await session.refresh(user)
    return user


async def authenticate_local_user(
    session: AsyncSession,
    email: str,
    password: str,
) -> User:
    """Verify email and password credentials against the existing ``User`` table.

    Args:
        session: Active async database session.
        email: User email address.
        password: Raw password to verify.

    Returns:
        Authenticated :class:`~db.models.User`.

    Raises:
        InvalidCredentialsError: If the user does not exist, has no password hash,
            or the password does not match.
        InactiveUserError: If the matching user is soft-disabled.
    """
    normalized = normalize_email(email)
    user = await session.scalar(
        select(User).where(func.lower(User.email) == normalized)
    )
    if user is None or not user.password_hash:
        raise InvalidCredentialsError("Invalid email or password")
    if not verify_password(password, user.password_hash):
        raise InvalidCredentialsError("Invalid email or password")
    if not user.is_active:
        raise InactiveUserError("User account is inactive")
    return user


async def upsert_oauth_user(
    session: AsyncSession,
    profile: OAuthUserProfile,
    *,
    email_verified: bool = False,
) -> User:
    """Find or create a ``User`` for a verified Google or Meta OAuth profile.

    Looks up strictly by ``(auth_provider, provider_user_id)`` first. If no
    provider match exists and ``profile.email`` is set, checks for an existing
    account with that normalized email: cross-provider or unverified email
    matches raise :class:`EmailConflictError` rather than silently logging into
    an existing local or other-provider account.

    Args:
        session: Active async database session.
        profile: Normalized profile returned by ``GoogleOAuth`` or ``MetaOAuth``.
        email_verified: Whether the caller verified email ownership before
            binding an existing same-provider row with missing ``provider_user_id``.

    Returns:
        Persisted internal :class:`~db.models.User`.

    Raises:
        EmailConflictError: If ``profile.email`` collides with an existing local
            or different-provider user, or an unverified same-provider row.
        InactiveUserError: If the matched user account is disabled.
    """
    provider = AuthProvider(profile.provider)
    normalized_email = normalize_email(profile.email) if profile.email else None

    user = await session.scalar(
        select(User).where(
            User.auth_provider == provider,
            User.provider_user_id == profile.provider_user_id,
        )
    )

    if user is None and normalized_email is not None:
        existing = await session.scalar(
            select(User).where(func.lower(User.email) == normalized_email)
        )
        if existing is not None:
            if existing.auth_provider != provider:
                raise EmailConflictError(
                    "An account with this email already exists with a different sign-in method"
                )
            if existing.provider_user_id is None and email_verified:
                existing.provider_user_id = profile.provider_user_id
                await session.commit()
                await session.refresh(existing)
                user = existing
            else:
                raise EmailConflictError("An account with this email already exists")

    if user is None:
        user = User(
            email=normalized_email,
            password_hash=None,
            auth_provider=provider,
            provider_user_id=profile.provider_user_id,
        )
        session.add(user)
        try:
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            user = await session.scalar(
                select(User).where(
                    User.auth_provider == provider,
                    User.provider_user_id == profile.provider_user_id,
                )
            )
            if user is None:
                raise EmailConflictError(
                    "An account with this email already exists"
                ) from exc
        else:
            await session.refresh(user)

    if not user.is_active:
        raise InactiveUserError("User account is inactive")
    return user
