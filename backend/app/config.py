"""Environment-backed application settings for the Kifi FastAPI backend."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()

_ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}
_ALLOWED_COOKIE_SAMESITES = {"lax", "strict", "none"}
_LOCALHOST_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    """Parse a boolean environment variable."""
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, default: int) -> int:
    """Parse an integer environment variable with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _parse_float(raw: str | None, default: float) -> float:
    """Parse a float environment variable with a fallback default."""
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def _resolve_auth_cookie_samesite(
    *,
    cookie_secure: bool,
    frontend_url: str,
    public_base_url: str,
) -> Literal["lax", "strict", "none"]:
    """Determine ``SameSite`` attribute for the auth cookie across local vs cross-site origins."""
    explicit = os.getenv("AUTH_COOKIE_SAMESITE", "").strip().lower()
    if explicit:
        if explicit not in _ALLOWED_COOKIE_SAMESITES:
            raise ValueError(f"Unsupported AUTH_COOKIE_SAMESITE: {explicit}")
        if explicit == "none" and not cookie_secure:
            raise ValueError("AUTH_COOKIE_SAMESITE='none' requires COOKIE_SECURE=true")
        return explicit  # type: ignore[return-value]

    if cookie_secure:
        parsed_fe = urlparse(frontend_url)
        fe_host = (parsed_fe.hostname or "").lower()
        be_host = (urlparse(public_base_url).hostname or "").lower()
        if (
            parsed_fe.scheme == "https"
            and fe_host
            and fe_host not in _LOCALHOST_HOSTS
            and (not be_host or fe_host != be_host)
        ):
            return "none"
    return "lax"


def _parse_csv(raw: str | None) -> tuple[str, ...]:
    """Split a comma-separated environment value into non-empty stripped items."""
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables.

    Attributes:
        database_url: Async SQLAlchemy connection URL.
        redis_url: Optional Redis connection URL for challenges, OAuth state,
            and token revocation. Leave blank when Redis is unavailable to use
            the in-memory fallback.
        use_in_memory_state_store: Explicit opt-in to force the in-memory state
            store even when ``redis_url`` is configured.
        require_redis: When ``True``, fail startup if Redis is missing or
            unreachable instead of falling back to memory.
        jwt_secret_key: Secret key used to sign and verify JWT access tokens.
        jwt_algorithm: HMAC signing algorithm for JWTs.
        jwt_expire_minutes: Access token lifetime in minutes.
        credentials_encryption_key: Fernet key used to encrypt social tokens in Redis.
        frontend_url: Default frontend origin for OAuth redirects.
        allowed_redirect_urls: Allow-listed redirect destinations/origins.
        cookie_secure: Whether auth/OAuth cookies require HTTPS.
        google_client_id: Google OAuth client ID.
        google_client_secret: Google OAuth client secret.
        google_redirect_uri: Registered Google OAuth callback URI.
        meta_app_id: Meta Business App ID for messaging/webhooks.
        meta_app_secret: Meta Business App secret for webhook HMAC signatures.
        llm_base_url: Base URL for the OpenAI-compatible LLM API.
        llm_api_key: API key for the LLM provider.
        llm_model: Default chat completion model name.
        llm_timeout_seconds: HTTP timeout for LLM requests in seconds.
        blob_read_write_token: Optional Vercel Blob read-write token for
            temporary large-ZIP uploads.
    """

    database_url: str
    redis_url: str
    use_in_memory_state_store: bool
    require_redis: bool
    jwt_secret_key: str
    jwt_algorithm: str
    jwt_expire_minutes: int
    credentials_encryption_key: str
    frontend_url: str
    allowed_redirect_urls: tuple[str, ...]
    cookie_secure: bool
    google_client_id: str | None
    google_client_secret: str | None
    google_redirect_uri: str | None
    meta_app_id: str | None
    meta_app_secret: str | None
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout_seconds: float
    blob_read_write_token: str = ""
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"


def get_settings() -> Settings:
    """Load current application settings from environment variables.

    Returns:
        A populated :class:`Settings` dataclass instance.

    Raises:
        ValueError: If ``JWT_ALGORITHM`` is not an allowed HMAC algorithm.
    """
    jwt_algorithm = os.getenv("JWT_ALGORITHM", "HS256").strip()
    if jwt_algorithm not in _ALLOWED_JWT_ALGORITHMS:
        raise ValueError(f"Unsupported JWT_ALGORITHM: {jwt_algorithm}")

    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").strip()
    public_base_url = os.getenv("PUBLIC_BASE_URL", "").strip()
    cookie_secure = _parse_bool(os.getenv("COOKIE_SECURE"), default=False)
    allowed = _parse_csv(os.getenv("ALLOWED_REDIRECT_URLS"))
    if not allowed:
        allowed = (frontend_url, "http://localhost:8000")

    return Settings(
        database_url=(
            os.getenv("DATABASE_POOLING_URL")
            or os.getenv("DATABASE_URL")
            or "sqlite+aiosqlite:///:memory:"
        ),
        redis_url=os.getenv("REDIS_URL", "").strip(),
        use_in_memory_state_store=_parse_bool(
            os.getenv("USE_IN_MEMORY_STATE_STORE"),
            default=False,
        ),
        require_redis=_parse_bool(
            os.getenv("REQUIRE_REDIS"),
            default=False,
        ),
        jwt_secret_key=os.getenv("JWT_SECRET_KEY", "").strip(),
        jwt_algorithm=jwt_algorithm,
        jwt_expire_minutes=_parse_int(os.getenv("JWT_EXPIRE_MINUTES"), 60),
        credentials_encryption_key=os.getenv("CREDENTIALS_ENCRYPTION_KEY", "").strip(),
        frontend_url=frontend_url,
        allowed_redirect_urls=allowed,
        cookie_secure=cookie_secure,
        auth_cookie_samesite=_resolve_auth_cookie_samesite(
            cookie_secure=cookie_secure,
            frontend_url=frontend_url,
            public_base_url=public_base_url,
        ),
        google_client_id=os.getenv("GOOGLE_CLIENT_ID") or None,
        google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET") or None,
        google_redirect_uri=os.getenv("GOOGLE_REDIRECT_URI") or None,
        meta_app_id=os.getenv("META_APP_ID") or None,
        meta_app_secret=os.getenv("META_APP_SECRET") or None,
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
        .strip()
        .rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini").strip(),
        llm_timeout_seconds=_parse_float(os.getenv("LLM_TIMEOUT_SECONDS"), 30.0),
        blob_read_write_token=os.getenv("BLOB_READ_WRITE_TOKEN", "").strip(),
    )


def is_allowed_redirect_url(url: str, settings: Settings) -> bool:
    """Return ``True`` only if *url* matches an allow-listed origin.

    Args:
        url: Candidate redirect URL.
        settings: Current application settings.

    Returns:
        ``True`` if *url* uses http/https and matches an allowed origin.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    candidate_origin = f"{parsed.scheme}://{parsed.netloc}".lower()

    for allowed in settings.allowed_redirect_urls:
        allowed_parsed = urlparse(allowed)
        if not allowed_parsed.scheme or not allowed_parsed.netloc:
            continue
        allowed_origin = f"{allowed_parsed.scheme}://{allowed_parsed.netloc}".lower()
        if candidate_origin == allowed_origin:
            return True
    return False
