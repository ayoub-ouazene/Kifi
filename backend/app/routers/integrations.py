"""Social integration routes for Telegram, Reddit, ZIP upload, and data_warehouse."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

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
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, is_allowed_redirect_url
from app.dependencies import (
    get_app_settings,
    get_current_user,
    get_db,
    get_session_factory,
    get_state_store,
)
from app.schemas.integrations import (
    ConversationSelectionRequest,
    ConversationSelectionResponse,
    IngestQueuedResponse,
    RagIndexRequest,
    RagIndexResponse,
    RedditIngestRequest,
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
    ZipUploadResponse,
)
from app.services.ingestion_bridge import (
    PersonaNotFoundError,
    ingest_reddit_pms,
    ingest_telegram_dialogs,
    ingest_zip_archive,
    list_warehouse_conversations,
    push_selected_to_rag,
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
from db.models import SocialConnectionStatus, SocialProvider, User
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
    response_model=IngestQueuedResponse,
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
) -> IngestQueuedResponse:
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

    owner_name = user_info.get("username") or current_user.email or "owner"
    background_tasks.add_task(
        ingest_telegram_dialogs,
        session_string=session_string,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        owner_name=str(owner_name),
        dialogs=[dialog.model_dump() for dialog in payload.dialogs],
        limit=payload.limit,
        session_factory=session_factory,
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
    response_model=IngestQueuedResponse,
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
) -> IngestQueuedResponse:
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
    background_tasks.add_task(
        ingest_reddit_pms,
        access_token=access_token,
        user_id=current_user.id,
        persona_id=payload.persona_id,
        owner_username=owner_username,
        max_pages=payload.max_pages,
        session_factory=session_factory,
    )
    return IngestQueuedResponse(
        platform="reddit",
        persona_id=payload.persona_id,
        items_queued=payload.max_pages,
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


@router.post("/zip/upload", response_model=ZipUploadResponse)
async def upload_zip_archive(
    persona_id: Annotated[uuid.UUID, Form()],
    owner_name: Annotated[str, Form(min_length=1, max_length=255)],
    file: Annotated[UploadFile, File()],
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ZipUploadResponse:
    """Extract a social ZIP archive, run ``clean_messages()``, and store in ``data_warehouse``."""
    try:
        raw_bytes = await _read_upload_with_limit(file, MAX_ZIP_UPLOAD_BYTES)
        result = await ingest_zip_archive(
            session,
            zip_bytes=raw_bytes,
            user_id=current_user.id,
            persona_id=persona_id,
            owner_name=owner_name,
        )
    except (PersonaNotFoundError, ZipParserError) as exc:
        raise _map_integration_exception(exc) from exc

    return ZipUploadResponse(persona_id=persona_id, **result)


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


@router.post("/rag/index", response_model=RagIndexResponse)
async def index_selected_conversations(
    payload: RagIndexRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> RagIndexResponse:
    """Forward only ``is_selected=True`` conversations from ``data_warehouse`` to RAG."""
    try:
        bundles = await push_selected_to_rag(
            session,
            user_id=current_user.id,
            persona_id=payload.persona_id,
        )
    except PersonaNotFoundError as exc:
        raise _map_integration_exception(exc) from exc

    total_messages = sum(len(b["messages"]) for b in bundles)
    return RagIndexResponse(
        persona_id=payload.persona_id,
        conversations_indexed=len(bundles),
        messages_indexed=total_messages,
    )
