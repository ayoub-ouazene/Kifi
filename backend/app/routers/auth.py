"""Authentication routes: JWT email/password auth and Google OAuth."""

import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, is_allowed_redirect_url
from app.dependencies import (
    get_app_settings,
    get_current_user,
    get_db,
    get_state_store,
)
from app.schemas.auth import (
    LoginRequest,
    LogoutResponse,
    OAuthExchangeRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.services.security import (
    TokenValidationError,
    create_access_token,
    create_oauth_handoff_token,
    decode_oauth_handoff_token,
)
from app.services.state_store import StateStore
from app.services.token_blacklist import revoke_access_token
from app.services.user_service import (
    EmailConflictError,
    InactiveUserError,
    InvalidCredentialsError,
    UserAlreadyExistsError,
    authenticate_local_user,
    get_user_by_id,
    register_local_user,
    upsert_oauth_user,
)
from auth import (
    GoogleOAuth,
    TokenExchangeError,
    generate_state,
    verify_state,
)
from db.models import User

logger = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])

_OAUTH_STATE_COOKIE = "oauth_state"
_OAUTH_COOKIE_PATH = "/auth"
_OAUTH_STATE_TTL_SECONDS = 600
_bearer_scheme = HTTPBearer(auto_error=False)


def _build_google_oauth_client(settings: Settings) -> GoogleOAuth:
    """Instantiate the Google OAuth client from env settings."""
    if (
        not settings.google_client_id
        or not settings.google_client_secret
        or not settings.google_redirect_uri
    ):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth is not configured on the server",
        )
    return GoogleOAuth(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.google_redirect_uri,
    )


def _oauth_error_response(status_code: int, detail: str) -> JSONResponse:
    """Return a JSON error and clear the single-use OAuth state cookie."""
    error_response = JSONResponse(status_code=status_code, content={"detail": detail})
    error_response.delete_cookie(_OAUTH_STATE_COOKIE, path=_OAUTH_COOKIE_PATH)
    return error_response


def _start_google_login(settings: Settings) -> RedirectResponse:
    """Generate state, store it in an HttpOnly cookie, and redirect to Google."""
    client = _build_google_oauth_client(settings)
    state = generate_state()
    login_url = client.get_login_url(state)

    redirect = RedirectResponse(url=login_url, status_code=status.HTTP_302_FOUND)
    redirect.set_cookie(
        key=_OAUTH_STATE_COOKIE,
        value=state,
        max_age=_OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=_OAUTH_COOKIE_PATH,
    )
    return redirect


async def _handle_google_callback(
    request: Request,
    code: str | None,
    state: str | None,
    error: str | None,
    session: AsyncSession,
    settings: Settings,
) -> Response:
    """Verify state, exchange authorization code, upsert user, and set JWT cookie."""
    saved_state = request.cookies.get(_OAUTH_STATE_COOKIE)

    if error:
        logger.warning("OAuth provider google returned an error parameter")
        return _oauth_error_response(
            status.HTTP_400_BAD_REQUEST,
            "OAuth authorization was denied or failed",
        )

    if not verify_state(saved_state, state):
        return _oauth_error_response(
            status.HTTP_401_UNAUTHORIZED,
            "OAuth state validation failed",
        )

    if not code:
        return _oauth_error_response(
            status.HTTP_400_BAD_REQUEST,
            "Provider did not return an authorization code",
        )

    client = _build_google_oauth_client(settings)
    try:
        profile = await client.get_user_profile(code)
    except (TokenExchangeError, httpx.HTTPError):
        logger.warning("OAuth token/profile exchange failed for provider google")
        return _oauth_error_response(
            status.HTTP_502_BAD_GATEWAY,
            "OAuth authentication failed",
        )

    try:
        user = await upsert_oauth_user(session, profile)
    except EmailConflictError as exc:
        return _oauth_error_response(status.HTTP_409_CONFLICT, str(exc))
    except InactiveUserError as exc:
        return _oauth_error_response(status.HTTP_403_FORBIDDEN, str(exc))

    try:
        access_token = create_access_token(user.id, settings)
    except ValueError:
        return _oauth_error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "JWT authentication is not configured",
        )

    destination = f"{settings.frontend_url.rstrip('/')}/auth/complete"
    if not is_allowed_redirect_url(destination, settings):
        return _oauth_error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Configured frontend redirect URL is not allow-listed",
        )

    cookie_samesite = getattr(settings, "auth_cookie_samesite", "lax")
    if settings.cookie_secure and cookie_samesite == "none":
        try:
            handoff_code = create_oauth_handoff_token(user.id, settings)
        except ValueError:
            return _oauth_error_response(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "JWT authentication is not configured",
            )
        destination = f"{destination}#code={handoff_code}"

    redirect = RedirectResponse(url=destination, status_code=status.HTTP_302_FOUND)
    redirect.delete_cookie(_OAUTH_STATE_COOKIE, path=_OAUTH_COOKIE_PATH)
    redirect.set_cookie(
        key="access_token",
        value=access_token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=cookie_samesite,
        path="/",
    )
    return redirect


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TokenResponse:
    """Register a local email/password user and issue a JWT access token."""
    try:
        user = await register_local_user(session, payload.email, payload.password)
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc

    try:
        token = create_access_token(user.id, settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TokenResponse:
    """Authenticate with email and password and return a JWT access token."""
    try:
        user = await authenticate_local_user(session, payload.email, payload.password)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InactiveUserError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc

    try:
        token = create_access_token(user.id, settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return TokenResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    state_store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> LogoutResponse:
    """Revoke the current JWT access token and clear the auth cookie.

    Blacklists the token's ``jti`` until its natural expiration so subsequent
    requests with the same Bearer token or cookie are rejected with HTTP 401.
    """
    token = (
        credentials.credentials if credentials else request.cookies.get("access_token")
    )
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        await revoke_access_token(state_store, token, settings)
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    response.delete_cookie(
        "access_token",
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite=getattr(settings, "auth_cookie_samesite", "lax"),
    )
    return LogoutResponse()


@router.post("/auth/oauth/exchange", response_model=TokenResponse)
async def exchange_oauth_handoff(
    payload: OAuthExchangeRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    state_store: Annotated[StateStore, Depends(get_state_store)],
) -> TokenResponse:
    """Exchange a short-lived cross-origin OAuth handoff token for a session JWT."""
    try:
        decoded = decode_oauth_handoff_token(payload.code, settings)
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if decoded.jti:
        replay_key = f"oauth_handoff_used:{decoded.jti}"
        if await state_store.get_json(replay_key) is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OAuth exchange code has already been used",
                headers={"WWW-Authenticate": "Bearer"},
            )
        await state_store.set_json(replay_key, {"used": True}, ttl_seconds=120)

    user = await get_user_by_id(session, decoded.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    access_token = create_access_token(user.id, settings)
    response.set_cookie(
        key="access_token",
        value=access_token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=getattr(settings, "auth_cookie_samesite", "lax"),
        path="/",
    )
    return TokenResponse(
        access_token=access_token,
        user=UserResponse.model_validate(user),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    """Return the currently authenticated user's profile."""
    return UserResponse.model_validate(current_user)


@router.get("/auth/google/login")
async def google_login(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RedirectResponse:
    """Initiate Google OAuth 2.0 login with CSRF state cookie."""
    return _start_google_login(settings)


@router.get("/auth/google/callback")
async def google_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> Response:
    """Handle Google OAuth 2.0 callback and authenticate the user."""
    return await _handle_google_callback(request, code, state, error, session, settings)
