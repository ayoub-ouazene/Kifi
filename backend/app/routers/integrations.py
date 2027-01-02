"""Social integration routes for Telegram, Reddit, ZIP upload, and data_warehouse."""

import hashlib
import io
import ipaddress
import logging
import os
import secrets
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, is_allowed_redirect_url
from app.dependencies import (
    get_app_settings,
    get_current_user,
    get_db,
    get_indexing_dispatcher,
    get_session_factory,
    get_state_store,
)
from app.schemas.integrations import (
    ConversationSelectionRequest,
    ConversationSelectionResponse,
    IndexingJobQueuedResponse,
    IndexingJobResponse,
    RagIndexRequest,
    RedditIngestRequest,
    TelegramBotLinkResponse,
    TelegramBotStatusResponse,
    TelegramBotUnlinkResponse,
    TelegramCancelCodeResponse,
    TelegramChallengeRequest,
    TelegramDialogsResponse,
    TelegramIngestRequest,
    TelegramSendCodeRequest,
    TelegramSendCodeResponse,
    TelegramVerify2FARequest,
    TelegramVerifyCodeRequest,
    TelegramVerifyResponse,
    WarehouseConversationsResponse,
    ZipBlobUploadRequest,
)
from app.services import ingestion_bridge
from app.services.indexing_queue import (
    IndexingJobDispatcher,
    IndexingJobNotFoundError,
    JobHandler,
    create_indexing_job,
    get_indexing_job,
    list_indexing_jobs,
)
from app.services.ingestion_bridge import (
    PersonaNotFoundError,
    list_warehouse_conversations,
    update_conversation_selection,
    verify_persona_ownership,
)
from app.services.security import EncryptionError
from app.services.social_store import (
    SocialConnectionNotFoundError,
    load_reddit_connection,
    load_telegram_session,
    mark_social_connection_status,
    save_reddit_connection,
    save_telegram_connection,
)
from app.services.state_store import StateStore
from auth import generate_state, verify_state
from db.models import (
    BusinessConnection,
    IndexingJobType,
    SocialConnectionStatus,
    SocialProvider,
    TelegramLinkToken,
    User,
)
from ingestion.zip_parser import (
    ArchiveTooLargeError,
    InvalidArchiveError,
    UnsupportedExportError,
    ZipParserError,
)
from integrations import (
    IntegrationConfigError,
    RedditAPIError,
    RedditRateLimitError,
    RedditTokenError,
    TelegramAuthError,
    TelegramIntegrationError,
    TelegramRateLimitError,
    cancel_telegram_code,
    exchange_reddit_code,
    get_reddit_auth_url,
    get_reddit_user_profile,
    list_telegram_dialogs,
    refresh_reddit_token,
    resend_telegram_code,
    send_telegram_code,
    verify_telegram_2fa,
    verify_telegram_code,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

_CHALLENGE_TTL_SECONDS = 600
MAX_ZIP_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB raw ZIP upload cap
_ZIP_READ_CHUNK_BYTES = 64 * 1024  # 64 KB streaming read chunks
_BLOB_DELETE_ENDPOINT = "https://vercel.com/api/blob/delete"
_BLOB_HOST_SUFFIX = ".blob.vercel-storage.com"


def _tg_challenge_key(user_id: uuid.UUID, challenge_id: str) -> str:
    return f"tg:challenge:{user_id}:{challenge_id}"


def _reddit_state_key(state: str) -> str:
    return f"reddit:state:{state}"


def _map_integration_exception(exc: Exception) -> HTTPException:
    """Translate integration and storage exceptions into safe HTTP errors."""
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
    if isinstance(exc, (IntegrationConfigError, EncryptionError)):
        logger.error("Server integration/encryption configuration error: %s", exc)
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Integration is not configured properly on the server",
        )
    if isinstance(exc, (SocialConnectionNotFoundError, PersonaNotFoundError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ArchiveTooLargeError):
        return HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        )
    if isinstance(exc, (InvalidArchiveError, UnsupportedExportError, ZipParserError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise exc


async def _enqueue_indexing_job(
    *,
    session: AsyncSession,
    background_tasks: BackgroundTasks,
    dispatcher: IndexingJobDispatcher,
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    job_type: IndexingJobType,
    platform: str | None,
    items_total: int,
    handler: JobHandler,
) -> IndexingJobQueuedResponse:
    """Persist a pending job and schedule its background handler.

    Args:
        session: Request-scoped async database session.
        background_tasks: FastAPI background task collector.
        dispatcher: Dispatcher that runs the worker after the response.
        session_factory: Async session factory for background worker sessions.
        user_id: UUID of the job owner.
        persona_id: UUID of the target persona.
        job_type: Kind of ingestion or indexing work.
        platform: Optional source platform label.
        items_total: Number of queued source items.
        handler: Awaitable callable performing the actual work.

    Returns:
        A queued-job response containing the pollable job id and status.
    """
    job = await create_indexing_job(
        session,
        user_id=user_id,
        persona_id=persona_id,
        job_type=job_type,
        platform=platform,
        items_total=items_total,
    )
    dispatcher.dispatch(
        background_tasks,
        job_id=job.id,
        handler=handler,
        session_factory=session_factory,
    )
    return IndexingJobQueuedResponse(
        job_id=job.id,
        status=job.status,
        job_type=job.job_type,
        persona_id=job.persona_id,
        platform=job.platform,
        items_queued=job.items_total,
    )


@router.get("/jobs/{job_id}", response_model=IndexingJobResponse)
async def get_indexing_job_route(
    job_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> IndexingJobResponse:
    """Poll the status and result of a user-owned indexing job."""
    try:
        job = await get_indexing_job(
            session,
            user_id=current_user.id,
            job_id=job_id,
        )
    except IndexingJobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return IndexingJobResponse.model_validate(job)


@router.get("/jobs", response_model=list[IndexingJobResponse])
async def list_indexing_jobs_route(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    persona_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[IndexingJobResponse]:
    """List indexing jobs owned by the authenticated user, newest first."""
    jobs = await list_indexing_jobs(
        session,
        user_id=current_user.id,
        persona_id=persona_id,
        limit=limit,
    )
    return [IndexingJobResponse.model_validate(job) for job in jobs]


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
    return TelegramSendCodeResponse(
        challenge_id=challenge_id,
        delivery_type=sent.get("delivery_type"),
        next_type=sent.get("next_type"),
        timeout=sent.get("timeout"),
    )


@router.post("/telegram/resend-code", response_model=TelegramSendCodeResponse)
async def telegram_resend_code(
    payload: TelegramChallengeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
) -> TelegramSendCodeResponse:
    """Resend a pending Telegram OTP code via its fallback delivery channel."""
    key = _tg_challenge_key(current_user.id, payload.challenge_id)
    cached = await store.get_json(key)
    if not cached:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram verification session expired or not found",
        )

    try:
        sent = await resend_telegram_code(
            phone_number=cached["phone_number"],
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

    cached["phone_code_hash"] = sent["phone_code_hash"]
    cached["temp_session"] = sent["temp_session"]
    await store.set_json(key, cached, ttl_seconds=_CHALLENGE_TTL_SECONDS)
    return TelegramSendCodeResponse(
        challenge_id=payload.challenge_id,
        delivery_type=sent.get("delivery_type"),
        next_type=sent.get("next_type"),
        timeout=sent.get("timeout"),
    )


@router.post("/telegram/cancel-code", response_model=TelegramCancelCodeResponse)
async def telegram_cancel_code(
    payload: TelegramChallengeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    store: Annotated[StateStore, Depends(get_state_store)],
) -> TelegramCancelCodeResponse:
    """Cancel a pending Telegram OTP request and delete its Redis challenge."""
    key = _tg_challenge_key(current_user.id, payload.challenge_id)
    cached = await store.get_json(key)
    if not cached:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Telegram verification session expired or not found",
        )

    try:
        cancelled = await cancel_telegram_code(
            phone_number=cached["phone_number"],
            phone_code_hash=cached["phone_code_hash"],
            temp_session=cached["temp_session"],
        )
    except (TelegramIntegrationError, IntegrationConfigError) as exc:
        raise _map_integration_exception(exc) from exc
    finally:
        await store.delete(key)

    return TelegramCancelCodeResponse(cancelled=cancelled)


@router.post("/telegram/verify-code", response_model=TelegramVerifyResponse)
async def telegram_verify_code(
    payload: TelegramVerifyCodeRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TelegramVerifyResponse:
    """Verify a Telegram OTP code; request 2FA or persist encrypted session in PostgreSQL."""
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

    try:
        await save_telegram_connection(
            session=session,
            encryption_key=settings.credentials_encryption_key,
            user_id=current_user.id,
            session_string=result["session_string"],
            user_info=result["user_info"],
        )
    except EncryptionError as exc:
        raise _map_integration_exception(exc) from exc

    await store.delete(key)
    return TelegramVerifyResponse(status="authenticated", account=result["user_info"])


@router.post("/telegram/verify-2fa", response_model=TelegramVerifyResponse)
async def telegram_verify_2fa(
    payload: TelegramVerify2FARequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> TelegramVerifyResponse:
    """Complete Telegram 2FA verification and persist the encrypted session in PostgreSQL."""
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

    try:
        await save_telegram_connection(
            session=session,
            encryption_key=settings.credentials_encryption_key,
            user_id=current_user.id,
            session_string=result["session_string"],
            user_info=result["user_info"],
        )
    except EncryptionError as exc:
        raise _map_integration_exception(exc) from exc

    await store.delete(key)
    return TelegramVerifyResponse(status="authenticated", account=result["user_info"])


@router.get("/telegram/dialogs", response_model=TelegramDialogsResponse)
async def telegram_dialogs(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> TelegramDialogsResponse:
    """List Telegram dialogs using the user's encrypted session in PostgreSQL."""
    try:
        session_string, _ = await load_telegram_session(
            session,
            settings.credentials_encryption_key,
            current_user.id,
        )
        dialogs = await list_telegram_dialogs(session_string, limit=limit)
    except TelegramAuthError as exc:
        await mark_social_connection_status(
            session,
            current_user.id,
            SocialProvider.telegram,
            SocialConnectionStatus.revoked,
        )
        raise _map_integration_exception(exc) from exc
    except (
        SocialConnectionNotFoundError,
        TelegramRateLimitError,
        TelegramIntegrationError,
        IntegrationConfigError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    return TelegramDialogsResponse(dialogs=dialogs)


@router.post(
    "/telegram/ingest",
    response_model=IndexingJobQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def telegram_ingest(
    payload: TelegramIngestRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    settings: Annotated[Settings, Depends(get_app_settings)],
    dispatcher: Annotated[IndexingJobDispatcher, Depends(get_indexing_dispatcher)],
) -> IndexingJobQueuedResponse:
    """Queue Telegram history extraction, cleaning, and ``data_warehouse`` persistence."""
    try:
        await verify_persona_ownership(session, current_user.id, payload.persona_id)
        session_string, user_info = await load_telegram_session(
            session,
            settings.credentials_encryption_key,
            current_user.id,
        )
    except (PersonaNotFoundError, SocialConnectionNotFoundError) as exc:
        raise _map_integration_exception(exc) from exc

    owner_name = str(user_info.get("username") or current_user.email or "owner")
    dialogs = [dialog.model_dump() for dialog in payload.dialogs]

    async def _run_telegram_ingest() -> dict[str, Any]:
        return await ingestion_bridge.ingest_telegram_dialogs(
            session_string=session_string,
            user_id=current_user.id,
            persona_id=payload.persona_id,
            owner_name=owner_name,
            dialogs=dialogs,
            limit=payload.limit,
            session_factory=session_factory,
        )

    return await _enqueue_indexing_job(
        session=session,
        background_tasks=background_tasks,
        dispatcher=dispatcher,
        session_factory=session_factory,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        job_type=IndexingJobType.ingest_telegram,
        platform="telegram",
        items_total=len(dialogs),
        handler=_run_telegram_ingest,
    )


_SENSITIVE_BUSINESS_RIGHTS: tuple[str, ...] = (
    "can_edit_name",
    "can_edit_bio",
    "can_edit_profile_photo",
    "can_edit_username",
    "can_change_gift_settings",
    "can_view_gifts_and_stars",
    "can_convert_gifts_to_stars",
    "can_transfer_and_upgrade_gifts",
    "can_transfer_stars",
    "can_manage_stories",
    "can_delete_sent_messages",
    "can_delete_all_messages",
)


def _bot_usernames() -> tuple[str | None, str | None]:
    esc = os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None
    biz = os.getenv("TELEGRAM_BUSINESS_BOT_USERNAME", "").strip().lstrip("@") or None
    return esc, biz


@router.post("/telegram/bot-link", response_model=TelegramBotLinkResponse)
async def create_telegram_bot_link(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> TelegramBotLinkResponse:
    """Create a one-time SHA-256 hashed ``/start <token>`` deep link for Telegram bots."""
    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=10)

    await session.execute(
        delete(TelegramLinkToken).where(
            TelegramLinkToken.user_id == current_user.id,
            TelegramLinkToken.used_at.is_(None),
        )
    )
    session.add(
        TelegramLinkToken(
            token=token_hash,
            user_id=current_user.id,
            expires_at=expires_at,
        )
    )
    await session.commit()

    esc_user, biz_user = _bot_usernames()
    return TelegramBotLinkResponse(
        linked=current_user.telegram_chat_id is not None,
        telegram_username=current_user.telegram_username,
        expires_at=expires_at,
        escalation_bot_username=esc_user,
        escalation_bot_url=(
            f"https://t.me/{esc_user}?start={raw_token}" if esc_user else None
        ),
        business_bot_username=biz_user,
        business_bot_url=(
            f"https://t.me/{biz_user}?start={raw_token}" if biz_user else None
        ),
    )


@router.get("/telegram/bot-status", response_model=TelegramBotStatusResponse)
async def get_telegram_bot_status(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> TelegramBotStatusResponse:
    """Return Telegram Escalation Bot link and Secretary Mode Chat Automation status."""
    esc_user, biz_user = _bot_usernames()
    conn = await session.scalar(
        select(BusinessConnection)
        .where(BusinessConnection.workspace_id == current_user.id)
        .order_by(BusinessConnection.updated_at.desc())
    )
    rights = dict(conn.rights or {}) if conn is not None else {}
    extra_rights = [
        field for field in _SENSITIVE_BUSINESS_RIGHTS if bool(rights.get(field))
    ]
    is_enabled = bool(conn.is_enabled) if conn is not None else False
    return TelegramBotStatusResponse(
        linked=current_user.telegram_chat_id is not None,
        telegram_chat_id=current_user.telegram_chat_id,
        telegram_username=current_user.telegram_username,
        escalation_bot_username=esc_user,
        business_bot_username=biz_user,
        business_connected=is_enabled,
        business_can_reply=bool(is_enabled and conn is not None and conn.can_reply),
        business_connection_id=conn.business_connection_id if conn is not None else None,
        extra_rights_warning=extra_rights,
    )


@router.delete("/telegram/bot-link", response_model=TelegramBotUnlinkResponse)
async def unlink_telegram_bots(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> TelegramBotUnlinkResponse:
    """Clear the workspace's linked Telegram chat and unused link tokens."""
    current_user.telegram_chat_id = None
    current_user.telegram_username = None
    await session.execute(
        delete(TelegramLinkToken).where(
            TelegramLinkToken.user_id == current_user.id,
            TelegramLinkToken.used_at.is_(None),
        )
    )
    await session.commit()
    return TelegramBotUnlinkResponse(linked=False)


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
    session: Annotated[AsyncSession, Depends(get_db)],
    store: Annotated[StateStore, Depends(get_state_store)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> Response:
    """Verify Reddit OAuth2 state, exchange code, and store encrypted tokens in PostgreSQL."""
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
        user_id = uuid.UUID(str(cached["user_id"]))
        await save_reddit_connection(
            session=session,
            encryption_key=settings.credentials_encryption_key,
            user_id=user_id,
            tokens=tokens,
            profile=profile,
        )
    except (
        RedditTokenError,
        RedditRateLimitError,
        RedditAPIError,
        IntegrationConfigError,
        EncryptionError,
    ) as exc:
        raise _map_integration_exception(exc) from exc

    destination = f"{settings.frontend_url.rstrip('/')}/integrations/reddit/complete"
    if not is_allowed_redirect_url(destination, settings):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configured frontend redirect URL is not allow-listed",
        )
    return RedirectResponse(url=destination, status_code=status.HTTP_302_FOUND)


@router.post(
    "/reddit/ingest",
    response_model=IndexingJobQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reddit_ingest(
    payload: RedditIngestRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    settings: Annotated[Settings, Depends(get_app_settings)],
    dispatcher: Annotated[IndexingJobDispatcher, Depends(get_indexing_dispatcher)],
) -> IndexingJobQueuedResponse:
    """Refresh Reddit token if expiring and queue PM extraction to ``data_warehouse``."""
    try:
        await verify_persona_ownership(session, current_user.id, payload.persona_id)
        conn = await load_reddit_connection(
            session,
            settings.credentials_encryption_key,
            current_user.id,
        )
    except (PersonaNotFoundError, SocialConnectionNotFoundError) as exc:
        raise _map_integration_exception(exc) from exc

    access_token = conn["access_token"]
    profile = conn["profile"]
    expires_at: datetime = conn["expires_at"]

    if expires_at <= datetime.now(UTC) + timedelta(seconds=60):
        refresh_tok = conn.get("refresh_token")
        if not refresh_tok:
            await mark_social_connection_status(
                session,
                current_user.id,
                SocialProvider.reddit,
                SocialConnectionStatus.expired,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Reddit session expired. Please reconnect your Reddit account.",
            )
        try:
            refreshed = await refresh_reddit_token(refresh_tok)
            await save_reddit_connection(
                session=session,
                encryption_key=settings.credentials_encryption_key,
                user_id=current_user.id,
                tokens=refreshed,
                profile=profile,
            )
        except RedditTokenError as exc:
            await mark_social_connection_status(
                session,
                current_user.id,
                SocialProvider.reddit,
                SocialConnectionStatus.expired,
            )
            raise _map_integration_exception(exc) from exc
        except (
            RedditRateLimitError,
            RedditAPIError,
            IntegrationConfigError,
            EncryptionError,
        ) as exc:
            raise _map_integration_exception(exc) from exc

        access_token = refreshed["access_token"]

    owner_username = str(profile.get("name") or current_user.email or "me")

    async def _run_reddit_ingest() -> dict[str, Any]:
        return await ingestion_bridge.ingest_reddit_pms(
            access_token=access_token,
            user_id=current_user.id,
            persona_id=payload.persona_id,
            owner_username=owner_username,
            max_pages=payload.max_pages,
            session_factory=session_factory,
        )

    return await _enqueue_indexing_job(
        session=session,
        background_tasks=background_tasks,
        dispatcher=dispatcher,
        session_factory=session_factory,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        job_type=IndexingJobType.ingest_reddit,
        platform="reddit",
        items_total=payload.max_pages,
        handler=_run_reddit_ingest,
    )


async def _read_upload_with_limit(
    file: UploadFile,
    max_bytes: int,
) -> bytes:
    """Stream an ``UploadFile`` in chunks, aborting before exceeding *max_bytes*."""
    chunks: list[bytes] = []
    total_read = 0
    while True:
        chunk = await file.read(_ZIP_READ_CHUNK_BYTES)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise ArchiveTooLargeError(
                f"Uploaded ZIP archive exceeds maximum allowed size of {max_bytes} bytes."
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _queue_zip_ingest_job(
    *,
    raw_bytes: bytes,
    user_id: uuid.UUID,
    persona_id: uuid.UUID,
    owner_name: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: IndexingJobDispatcher,
) -> IndexingJobQueuedResponse:
    """Schedule background extraction and ``data_warehouse`` persistence for a ZIP."""

    async def _run_zip_ingest() -> dict[str, Any]:
        async with session_factory() as worker_session:
            return await ingestion_bridge.ingest_zip_archive(
                worker_session,
                zip_bytes=raw_bytes,
                user_id=user_id,
                persona_id=persona_id,
                owner_name=owner_name,
            )

    return await _enqueue_indexing_job(
        session=session,
        background_tasks=background_tasks,
        dispatcher=dispatcher,
        session_factory=session_factory,
        user_id=user_id,
        persona_id=persona_id,
        job_type=IndexingJobType.ingest_zip,
        platform=None,
        items_total=1,
        handler=_run_zip_ingest,
    )


def _safe_blob_log_target(raw_url: str) -> str:
    """Return ``scheme://host/path`` without query parameters or tokens."""
    parsed = urlparse(raw_url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _validate_vercel_blob_url(
    raw_url: str,
    *,
    allow_control_api: bool = False,
) -> str:
    """Validate that *raw_url* points strictly to an HTTPS Vercel Blob host.

    Args:
        raw_url: Candidate blob download or deletion URL.
        allow_control_api: When ``True``, also permits ``https://vercel.com/api/blob*``
            control-plane deletion URLs.

    Returns:
        The validated URL string.

    Raises:
        HTTPException: If the URL fails SSRF validation rules.
    """
    if not raw_url or any(ch.isspace() or ord(ch) < 32 for ch in raw_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    parsed = urlparse(raw_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        ) from exc

    if port is not None and port != 443:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    raw_host = parsed.hostname or ""
    if not raw_host or raw_host.endswith("."):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    hostname = raw_host.lower()
    try:
        ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        pass
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    is_blob_host = (
        hostname.endswith(_BLOB_HOST_SUFFIX)
        and hostname != _BLOB_HOST_SUFFIX.lstrip(".")
        and not hostname.startswith(".")
        and ".." not in hostname
    )
    is_control_api = hostname == "vercel.com" and (
        parsed.path == "/api/blob" or parsed.path.startswith("/api/blob/")
    )
    if not (is_blob_host or (allow_control_api and is_control_api)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or disallowed Vercel Blob URL",
        )

    return raw_url


async def _download_vercel_blob_zip(blob_url: str, token: str) -> bytes:
    """Stream a private Vercel Blob ZIP archive into memory up to the byte cap."""
    query_params = parse_qs(urlparse(blob_url).query, keep_blank_values=True)
    headers: dict[str, str] = {}
    if token and "vercel-blob-delegation" not in query_params:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with (
            httpx.AsyncClient(
                timeout=httpx.Timeout(120.0, connect=10.0),
                follow_redirects=False,
            ) as client,
            client.stream("GET", blob_url, headers=headers) as response,
        ):
            if 300 <= response.status_code < 400:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Blob download URL must not redirect",
                )
            if 400 <= response.status_code < 500:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Unable to fetch uploaded ZIP from temporary storage "
                        f"(HTTP {response.status_code})"
                    ),
                )
            if response.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Temporary cloud storage returned an upstream error",
                )

            content_length_raw = response.headers.get("content-length")
            if content_length_raw is not None:
                try:
                    content_length = int(content_length_raw)
                except ValueError:
                    content_length = None
                if content_length is not None and content_length > MAX_ZIP_UPLOAD_BYTES:
                    raise ArchiveTooLargeError(
                        "Uploaded ZIP archive exceeds maximum allowed size of "
                        f"{MAX_ZIP_UPLOAD_BYTES} bytes."
                    )

            chunks: list[bytes] = []
            total_read = 0
            async for chunk in response.aiter_bytes(_ZIP_READ_CHUNK_BYTES):
                if not chunk:
                    continue
                total_read += len(chunk)
                if total_read > MAX_ZIP_UPLOAD_BYTES:
                    raise ArchiveTooLargeError(
                        "Uploaded ZIP archive exceeds maximum allowed size of "
                        f"{MAX_ZIP_UPLOAD_BYTES} bytes."
                    )
                chunks.append(chunk)
            return b"".join(chunks)
    except httpx.HTTPError as exc:
        logger.warning(
            "Failed to download temporary blob %s: %s",
            _safe_blob_log_target(blob_url),
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to download uploaded ZIP from temporary cloud storage",
        ) from exc


async def _delete_vercel_blob_object(
    blob_url: str,
    delete_url: str | None,
    token: str,
) -> None:
    """Best-effort immediate deletion of a temporary Vercel Blob object."""
    if not delete_url and not token:
        return
    target = delete_url or _BLOB_DELETE_ENDPOINT
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=False,
        ) as client:
            if delete_url:
                resp = await client.delete(delete_url)
            else:
                resp = await client.post(
                    _BLOB_DELETE_ENDPOINT,
                    headers={"Authorization": f"Bearer {token}"},
                    json={"urls": [blob_url]},
                )
            if resp.status_code >= 400 and resp.status_code != 404:
                logger.warning(
                    "Temporary blob cleanup returned HTTP %s for %s",
                    resp.status_code,
                    _safe_blob_log_target(target),
                )
    except httpx.HTTPError as exc:
        logger.warning(
            "Temporary blob cleanup failed for %s: %s",
            _safe_blob_log_target(target),
            type(exc).__name__,
        )


@router.post(
    "/zip/upload",
    response_model=IndexingJobQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_zip_archive(
    persona_id: Annotated[uuid.UUID, Form()],
    owner_name: Annotated[str, Form(min_length=1, max_length=255)],
    file: Annotated[UploadFile, File()],
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    dispatcher: Annotated[IndexingJobDispatcher, Depends(get_indexing_dispatcher)],
) -> IndexingJobQueuedResponse:
    """Queue extraction, cleaning, and ``data_warehouse`` storage for a ZIP archive."""
    try:
        await verify_persona_ownership(session, current_user.id, persona_id)
        raw_bytes = await _read_upload_with_limit(file, MAX_ZIP_UPLOAD_BYTES)
    except (PersonaNotFoundError, ZipParserError) as exc:
        raise _map_integration_exception(exc) from exc

    return await _queue_zip_ingest_job(
        raw_bytes=raw_bytes,
        user_id=current_user.id,
        persona_id=persona_id,
        owner_name=owner_name,
        background_tasks=background_tasks,
        session=session,
        session_factory=session_factory,
        dispatcher=dispatcher,
    )


@router.post(
    "/zip/upload-url",
    response_model=IndexingJobQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_zip_archive_from_blob(
    payload: ZipBlobUploadRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    settings: Annotated[Settings, Depends(get_app_settings)],
    dispatcher: Annotated[IndexingJobDispatcher, Depends(get_indexing_dispatcher)],
) -> IndexingJobQueuedResponse:
    """Download a temporary Vercel Blob ZIP archive, delete the blob, and queue ingest."""
    try:
        await verify_persona_ownership(session, current_user.id, payload.persona_id)
    except PersonaNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    blob_url = _validate_vercel_blob_url(payload.blob_url, allow_control_api=False)
    delete_url = (
        _validate_vercel_blob_url(payload.delete_url, allow_control_api=True)
        if payload.delete_url is not None
        else None
    )

    token = settings.blob_read_write_token
    try:
        raw_bytes = await _download_vercel_blob_zip(blob_url, token)
    except ZipParserError as exc:
        raise _map_integration_exception(exc) from exc
    finally:
        await _delete_vercel_blob_object(blob_url, delete_url, token)

    if not raw_bytes or not zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be a valid .zip archive",
        )

    return await _queue_zip_ingest_job(
        raw_bytes=raw_bytes,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        owner_name=payload.owner_name,
        background_tasks=background_tasks,
        session=session,
        session_factory=session_factory,
        dispatcher=dispatcher,
    )


@router.get("/conversations", response_model=WarehouseConversationsResponse)
async def get_warehouse_conversations(
    persona_id: Annotated[uuid.UUID, Query()],
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> WarehouseConversationsResponse:
    """List cleaned conversations in ``data_warehouse`` for user selection."""
    try:
        conversations = await list_warehouse_conversations(
            session,
            user_id=current_user.id,
            persona_id=persona_id,
        )
    except PersonaNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    return WarehouseConversationsResponse(
        persona_id=persona_id,
        conversations=conversations,
    )


@router.patch(
    "/conversations/selection",
    response_model=ConversationSelectionResponse,
)
async def patch_conversation_selection(
    payload: ConversationSelectionRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ConversationSelectionResponse:
    """Toggle ``is_selected`` on cleaned ``data_warehouse`` conversations."""
    try:
        updated = await update_conversation_selection(
            session,
            user_id=current_user.id,
            persona_id=payload.persona_id,
            conversation_ids=payload.conversation_ids,
            is_selected=payload.is_selected,
        )
    except PersonaNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    return ConversationSelectionResponse(
        persona_id=payload.persona_id,
        updated_messages=updated,
        is_selected=payload.is_selected,
    )


@router.post(
    "/rag/index",
    response_model=IndexingJobQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def index_selected_conversations(
    payload: RagIndexRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession], Depends(get_session_factory)
    ],
    dispatcher: Annotated[IndexingJobDispatcher, Depends(get_indexing_dispatcher)],
) -> IndexingJobQueuedResponse:
    """Queue vector indexing for selected ``data_warehouse`` conversations."""
    try:
        await verify_persona_ownership(session, current_user.id, payload.persona_id)
    except PersonaNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    async def _run_rag_index() -> dict[str, Any]:
        return await ingestion_bridge.index_selected_conversations(
            user_id=current_user.id,
            persona_id=payload.persona_id,
            session_factory=session_factory,
        )

    return await _enqueue_indexing_job(
        session=session,
        background_tasks=background_tasks,
        dispatcher=dispatcher,
        session_factory=session_factory,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        job_type=IndexingJobType.index_rag,
        platform=None,
        items_total=0,
        handler=_run_rag_index,
    )
