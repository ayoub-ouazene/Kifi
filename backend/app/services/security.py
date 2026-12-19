"""Security helpers: Argon2 password hashing, JWT tokens, and Fernet encryption."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings

_password_hasher = PasswordHasher()


class TokenValidationError(Exception):
    """Raised when a JWT access token is missing, invalid, or expired."""


class EncryptionError(Exception):
    """Raised when credential encryption or decryption fails."""


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id.

    Args:
        password: Plaintext password provided by the user.

    Returns:
        Encoded Argon2 password hash string.
    """
    return _password_hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash.

    Args:
        plain_password: Candidate plaintext password.
        password_hash: Stored Argon2 hash from ``User.password_hash``.

    Returns:
        ``True`` if the password matches, otherwise ``False``.
    """
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def create_access_token(
    user_id: uuid.UUID | str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed JWT access token for an authenticated user.

    Args:
        user_id: Internal UUID of the user.
        settings: Application settings containing JWT secret, algorithm, and TTL.
        expires_delta: Optional custom token lifetime.

    Returns:
        Encoded JWT string.

    Raises:
        ValueError: If ``JWT_SECRET_KEY`` is not configured.
    """
    if not settings.jwt_secret_key:
        raise ValueError("JWT_SECRET_KEY must be configured in the environment")

    now = datetime.now(UTC)
    lifetime = expires_delta or timedelta(minutes=settings.jwt_expire_minutes)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "iat": now,
        "exp": now + lifetime,
    }
    return jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


def decode_access_token(token: str, settings: Settings) -> uuid.UUID:
    """Decode and validate a JWT access token, returning the user's UUID.

    Args:
        token: Encoded JWT bearer/cookie string.
        settings: Application settings containing JWT secret and allowed algorithm.

    Returns:
        Internal user ``UUID`` extracted from the ``sub`` claim.

    Raises:
        TokenValidationError: If the secret is missing, signature fails,
            token is expired, or claims are invalid.
    """
    if not settings.jwt_secret_key:
        raise TokenValidationError("JWT authentication is not configured")

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenValidationError("Invalid or expired authentication token") from exc

    if payload.get("type") != "access":
        raise TokenValidationError("Invalid token type")

    try:
        return uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise TokenValidationError("Invalid token subject") from exc


def _build_fernet(encryption_key: str) -> Fernet:
    """Instantiate a Fernet cipher from a base64-encoded 32-byte key."""
    if not encryption_key:
        raise EncryptionError("CREDENTIALS_ENCRYPTION_KEY must be configured")
    try:
        return Fernet(encryption_key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise EncryptionError(
            "CREDENTIALS_ENCRYPTION_KEY is not a valid Fernet key"
        ) from exc


def validate_encryption_key(encryption_key: str) -> None:
    """Validate that ``CREDENTIALS_ENCRYPTION_KEY`` is configured and well-formed.

    Args:
        encryption_key: Base64-encoded Fernet key from the environment.

    Raises:
        EncryptionError: If the key is empty or invalid.
    """
    _build_fernet(encryption_key)


def encrypt_secret(plaintext: str, encryption_key: str) -> str:
    """Encrypt a sensitive credential string with Fernet.

    Args:
        plaintext: Raw session string or OAuth token.
        encryption_key: Base64-encoded Fernet key from the environment.

    Returns:
        Encrypted UTF-8 token string.
    """
    fernet = _build_fernet(encryption_key)
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, encryption_key: str) -> str:
    """Decrypt a Fernet-encrypted credential string.

    Args:
        ciphertext: Encrypted token string loaded from Redis.
        encryption_key: Base64-encoded Fernet key from the environment.

    Returns:
        Decrypted plaintext string.

    Raises:
        EncryptionError: If the key is invalid or the ciphertext cannot be decrypted.
    """
    fernet = _build_fernet(encryption_key)
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise EncryptionError("Stored credentials could not be decrypted") from exc
