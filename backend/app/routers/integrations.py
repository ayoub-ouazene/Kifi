"""Social integration routes for Telegram MTProto and Reddit OAuth2."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Response,
    status,
)
from fastapi.responses import RedirectResponse

from app.config import Settings, is_allowed_redirect_url
from app.dependencies import get_app_settings, get_current_user, get_state_store
from app.schemas.integrations import (
    IngestQueuedResponse,
    RedditIngestRequest,
    TelegramDialogsResponse,
    TelegramIngestRequest,
    TelegramSendCodeRequest,
    TelegramSendCodeResponse,
    TelegramVerify2FARequest,
    TelegramVerifyCodeRequest,
    TelegramVerifyResponse,
)
from app.services.ingestion_bridge import ingest_reddit_pms, ingest_telegram_dialogs
from app.services.social_store import (
    SocialConnectionNotFoundError,
    load_reddit_connection,
    load_telegram_session,
    save_reddit_connection,
    save_telegram_connection,
)
from app.services.state_store import StateStore
from auth import generate_state, verify_state
from db.models import User
from integrations import (
    IntegrationConfigError,
    RedditAPIError,
    RedditRateLimitError,
    RedditTokenError,
    TelegramAuthError,
    TelegramIntegrationError,
    TelegramRateLimitError,
    exchange_reddit_code,
    get_reddit_auth_url,
    get_reddit_user_profile,
    list_telegram_dialogs,
    refresh_reddit_token,
    send_telegram_code,
    verify_telegram_2fa,
    verify_telegram_code,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

_CHALLENGE_TTL_SECONDS = 600


def _tg_challenge_key(user_id: uuid.UUID, challenge_id: str) -> str:
    return f"tg:challenge:{user_id}:{challenge_id}"


def _reddit_state_key(state: str) -> str:
    return f"reddit:state:{state}"


def _map_integration_exception(exc: Exception) -> HTTPException:
    """Translate ``integrations`` exceptions into safe HTTP exceptions."""
    if isinstance(exc, TelegramRateLimitError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Telegram rate limit exceeded. Please try again later.",
            headers=headers,
        )
    if isinstance(exc, TelegramAuthError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, TelegramIntegrationError):
        logger.warning("Upstream Telegram integration error: %s", exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Telegram upstream service error",
        )
    if isinstance(exc, RedditRateLimitError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Reddit rate limit exceeded. Please try again later.",
        )
    if isinstance(exc, RedditTokenError):
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Reddit authorization failed or expired. Please reconnect Reddit.",
        )
    if isinstance(exc, RedditAPIError):
        logger.warning("Upstream Reddit API error: %s", exc)
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Reddit upstream service error",
        )
    if isinstance(exc, IntegrationConfigError):
        logger.error("Integration configuration error: %s", exc)
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Integration is not configured on the server",
        )
    if isinstance(exc, SocialConnectionNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    raise exc


@router.post("/telegram/send-code", response_model=TelegramSendCodeResponse)
async def telegram_send_code(
    payload: TelegramSendCodeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
) -> TelegramSendCodeResponse:
    """Send a Telegram OTP code and store the temporary challenge in Redis (TTL 600s)."""
    try:
        sent = await send_telegram_code(payload.phone_number)
    except (
        TelegramRateLimitError,
        TelegramAuthError,
        TelegramIntegrationError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    challenge_id = str(uuid.uuid4())
    await store.set_json(
        _tg_challenge_key(current_user.id, challenge_id),
        {
            "phone_number": payload.phone_number,
            "phone_code_hash": sent["phone_code_hash"],
            "temp_session": sent["temp_session"],
        },
        ttl_seconds=_CHALLENGE_TTL_SECONDS,
    )
    return TelegramSendCodeResponse(challenge_id=challenge_id)


@router.post("/telegram/verify-code", response_model=TelegramVerifyResponse)
async def telegram_verify_code(
    payload: TelegramVerifyCodeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TelegramVerifyResponse:
    """Verify a Telegram OTP code; request 2FA or persist encrypted session in Redis."""
    key = _tg_challenge_key(current_user.id, payload.challenge_id)
    cached = await store.get_json(key)
    if not cached:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram verification session expired or not found",
        )

    try:
        result = await verify_telegram_code(
            phone_number=cached["phone_number"],
            code=payload.code,
            phone_code_hash=cached["phone_code_hash"],
            temp_session=cached["temp_session"],
        )
    except (
        TelegramRateLimitError,
        TelegramAuthError,
        TelegramIntegrationError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    if result["status"] == "2fa_required":
        cached["temp_session"] = result["temp_session"]
        await store.set_json(key, cached, ttl_seconds=_CHALLENGE_TTL_SECONDS)
        return TelegramVerifyResponse(
            status="2fa_required",
            challenge_id=payload.challenge_id,
        )

    await store.delete(key)
    await save_telegram_connection(
        store=store,
        encryption_key=settings.credentials_encryption_key,
        user_id=current_user.id,
        session_string=result["session_string"],
        user_info=result["user_info"],
    )
    return TelegramVerifyResponse(status="authenticated", account=result["user_info"])


@router.post("/telegram/verify-2fa", response_model=TelegramVerifyResponse)
async def telegram_verify_2fa(
    payload: TelegramVerify2FARequest,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TelegramVerifyResponse:
    """Complete Telegram 2FA verification and store the encrypted session in Redis."""
    key = _tg_challenge_key(current_user.id, payload.challenge_id)
    cached = await store.get_json(key)
    if not cached or not cached.get("temp_session"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram verification session expired or not found",
        )

    try:
        result = await verify_telegram_2fa(
            password=payload.password,
            temp_session=cached["temp_session"],
        )
    except (
        TelegramRateLimitError,
        TelegramAuthError,
        TelegramIntegrationError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    await store.delete(key)
    await save_telegram_connection(
        store=store,
        encryption_key=settings.credentials_encryption_key,
        user_id=current_user.id,
        session_string=result["session_string"],
        user_info=result["user_info"],
    )
    return TelegramVerifyResponse(status="authenticated", account=result["user_info"])


@router.get("/telegram/dialogs", response_model=TelegramDialogsResponse)
async def telegram_dialogs(
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> TelegramDialogsResponse:
    """List Telegram dialogs using the user's encrypted session stored in Redis."""
    try:
        session_string, _ = await load_telegram_session(
            store,
            settings.credentials_encryption_key,
            current_user.id,
        )
        dialogs = await list_telegram_dialogs(session_string, limit=limit)
    except (
        SocialConnectionNotFoundError,
        TelegramRateLimitError,
        TelegramAuthError,
        TelegramIntegrationError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    return TelegramDialogsResponse(dialogs=dialogs)


@router.post(
    "/telegram/ingest",
    response_model=IngestQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def telegram_ingest(
    payload: TelegramIngestRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> IngestQueuedResponse:
    """Queue Telegram history extraction and forwarding into the RAG pipeline."""
    try:
        session_string, user_info = await load_telegram_session(
            store,
            settings.credentials_encryption_key,
            current_user.id,
        )
    except SocialConnectionNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    owner_name = (
        user_info.get("username")
        or user_info.get("first_name")
        or current_user.email
        or "owner"
    )
    background_tasks.add_task(
        ingest_telegram_dialogs,
        session_string=session_string,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        owner_name=str(owner_name),
        dialogs=[dialog.model_dump() for dialog in payload.dialogs],
        limit=payload.limit,
    )
    return IngestQueuedResponse(
        platform="telegram",
        persona_id=payload.persona_id,
        items_queued=len(payload.dialogs),
    )


@router.get("/reddit/login")
async def reddit_login(
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
) -> RedirectResponse:
    """Generate CSRF state, save it in Redis (TTL 600s), and redirect to Reddit."""
    state = generate_state()
    try:
        auth_url = get_reddit_auth_url(state)
    except IntegrationConfigError as exc:
        raise _map_integration_exception(exc) from exc

    await store.set_json(
        _reddit_state_key(state),
        {"state": state, "user_id": str(current_user.id)},
        ttl_seconds=_CHALLENGE_TTL_SECONDS,
    )
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@router.get("/reddit/callback")
async def reddit_callback(
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> Response:
    """Verify Reddit OAuth2 state, exchange code, and store encrypted tokens in Redis."""
    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reddit authorization was denied or failed",
        )

    cached: dict[str, Any] | None = None
    if state:
        key = _reddit_state_key(state)
        cached = await store.get_json(key)
        await store.delete(key)

    saved_state = cached.get("state") if cached else None
    if not verify_state(saved_state, state) or not cached or not cached.get("user_id"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Reddit OAuth state",
        )

    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reddit did not return an authorization code",
        )

    try:
        tokens = await exchange_reddit_code(code)
        profile = await get_reddit_user_profile(tokens["access_token"])
    except (
        RedditTokenError,
        RedditRateLimitError,
        RedditAPIError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    user_id = uuid.UUID(str(cached["user_id"]))
    await save_reddit_connection(
        store=store,
        encryption_key=settings.credentials_encryption_key,
        user_id=user_id,
        tokens=tokens,
        profile=profile,
    )

    destination = f"{settings.frontend_url.rstrip('/')}/integrations/reddit/complete"
    if not is_allowed_redirect_url(destination, settings):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configured frontend redirect URL is not allow-listed",
        )
    return RedirectResponse(url=destination, status_code=status.HTTP_302_FOUND)


@router.post(
    "/reddit/ingest",
    response_model=IngestQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reddit_ingest(
    payload: RedditIngestRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> IngestQueuedResponse:
    """Refresh Reddit token if expiring and queue PM extraction to the RAG pipeline."""
    try:
        conn = await load_reddit_connection(
            store,
            settings.credentials_encryption_key,
            current_user.id,
        )
    except SocialConnectionNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    access_token = conn["access_token"]
    profile = conn["profile"]
    expires_at: datetime = conn["expires_at"]

    if expires_at <= datetime.now(UTC) + timedelta(seconds=60):
        refresh_tok = conn.get("refresh_token")
        if not refresh_tok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Reddit session expired. Please reconnect your Reddit account.",
            )
        try:
            refreshed = await refresh_reddit_token(refresh_tok)
        except (
            RedditTokenError,
            RedditRateLimitError,
            IntegrationConfigError,
        ) as exc:
            raise _map_integration_exception(exc) from exc

        await save_reddit_connection(
            store=store,
            encryption_key=settings.credentials_encryption_key,
            user_id=current_user.id,
            tokens=refreshed,
            profile=profile,
        )
        access_token = refreshed["access_token"]

    owner_username = str(profile.get("name") or current_user.email or "me")
    background_tasks.add_task(
        ingest_reddit_pms,
        access_token=access_token,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        owner_username=owner_username,
        max_pages=payload.max_pages,
    )
    return IngestQueuedResponse(
        platform="reddit",
        persona_id=payload.persona_id,
        items_queued=payload.max_pages,
    )
