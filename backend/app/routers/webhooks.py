"""Public webhook endpoints for Meta (Messenger, Instagram, WhatsApp) and Telegram."""

import json
import os
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from app.config import Settings
from app.dependencies import get_app_settings, get_rag_bridge, get_session_factory
from app.services.state_store import RedisStateStore
from app.services.webhook_runtime import WebhookRuntime, build_webhook_runtime
from live_adapters import meta as live_meta
from live_adapters.exceptions import WebhookSignatureError, WebhookVerificationError
from live_adapters.meta import (
    parse_instagram_webhook_payload,
    parse_messenger_webhook_payload,
    verify_meta_webhook_challenge,
    verify_webhook_signature,
)
from live_adapters.whatsapp import parse_whatsapp_webhook_payload
from rag_bridge import RAGWebSocketBridge
from telegram_bot.exceptions import TelegramBotConfigError, TelegramWebhookAuthError
from telegram_bot.webhook import SECRET_TOKEN_HEADER, TelegramWebhookHandler

router = APIRouter(tags=["webhooks"])

MetaPlatformParam = Literal["messenger", "instagram", "whatsapp"]

_INITIAL_META_SETTINGS = live_meta.settings
_VERIFY_TOKEN_ENV_BY_PLATFORM: dict[str, str] = {
    "messenger": "META_MESSENGER_VERIFY_TOKEN",
    "instagram": "META_INSTAGRAM_VERIFY_TOKEN",
    "whatsapp": "META_WHATSAPP_VERIFY_TOKEN",
}


def get_webhook_runtime(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    rag_bridge: Annotated[RAGWebSocketBridge, Depends(get_rag_bridge)],
) -> WebhookRuntime:
    """Retrieve or lazily construct the application's :class:`WebhookRuntime`."""
    runtime = getattr(request.app.state, "webhook_runtime", None)
    if runtime is None:
        factory_dep = request.app.dependency_overrides.get(
            get_session_factory, get_session_factory
        )
        session_factory = factory_dep()
        state_store = getattr(request.app.state, "state_store", None)
        redis_enabled = (
            isinstance(state_store, RedisStateStore)
            if state_store is not None
            else None
        )
        runtime = build_webhook_runtime(
            session_factory,
            rag_bridge,
            settings,
            redis_enabled=redis_enabled,
        )
        request.app.state.webhook_runtime = runtime
    return runtime


def _parse_json_object(raw_body: bytes) -> dict[str, Any]:
    """Decode *raw_body* as a JSON object or raise HTTP 400."""
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload must be a JSON object",
        )
    return payload


async def _parse_meta_events(
    platform: MetaPlatformParam,
    payload: dict[str, Any],
    runtime: WebhookRuntime,
):
    """Dispatch Meta webhook payload to the matching product parser."""
    if platform == "messenger":
        return await parse_messenger_webhook_payload(payload, runtime.account_resolver)
    if platform == "instagram":
        return await parse_instagram_webhook_payload(payload, runtime.account_resolver)
    return await parse_whatsapp_webhook_payload(payload, runtime.account_resolver)


async def _handle_telegram_webhook(
    request: Request,
    secret_header: str | None,
    handler: TelegramWebhookHandler | None,
    *,
    bot_label: str,
) -> dict[str, str]:
    """Parse, validate, and dispatch one Telegram webhook update."""
    raw_body = await request.body()
    payload = _parse_json_object(raw_body)
    if handler is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Telegram {bot_label} webhook is not configured",
        )
    try:
        outcome = await handler.handle_raw_update(secret_header, payload)
    except TelegramWebhookAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except TelegramBotConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Telegram {bot_label} webhook is not configured",
        ) from exc
    except (TypeError, ValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Telegram update payload",
        ) from exc
    return {"status": outcome}


@router.get("/webhooks/meta/{platform}", response_class=PlainTextResponse)
async def meta_webhook_verify(
    platform: MetaPlatformParam,
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    """Verify Meta GET webhook subscription challenge for Messenger, IG, or WhatsApp."""
    expected_override: str | None = None
    if live_meta.settings is _INITIAL_META_SETTINGS:
        env_key = _VERIFY_TOKEN_ENV_BY_PLATFORM[platform]
        fresh_token = (
            os.getenv(env_key, "").strip()
            or os.getenv("META_WEBHOOK_VERIFY_TOKEN", "").strip()
            or None
        )
        initial_token = _INITIAL_META_SETTINGS.get_verify_token(platform)
        if fresh_token != initial_token:
            expected_override = fresh_token or ""

    try:
        if expected_override is not None:
            challenge = verify_meta_webhook_challenge(
                platform,
                hub_mode,
                hub_verify_token,
                hub_challenge,
                expected_token=expected_override,
            )
        else:
            challenge = verify_meta_webhook_challenge(
                platform,
                hub_mode,
                hub_verify_token,
                hub_challenge,
            )
    except WebhookVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    return PlainTextResponse(content=challenge)


@router.post("/webhooks/meta/{platform}")
async def meta_webhook_ingest(
    platform: MetaPlatformParam,
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_app_settings)],
    runtime: Annotated[WebhookRuntime, Depends(get_webhook_runtime)],
) -> dict[str, Any]:
    """Authenticate Meta webhook HMAC-SHA256 signature and enqueue parsed DM events."""
    raw_body = await request.body()
    sig_header = request.headers.get("X-Hub-Signature-256")
    try:
        verify_webhook_signature(
            raw_body,
            sig_header,
            settings.meta_app_secret or "",
        )
    except WebhookSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    payload = _parse_json_object(raw_body)
    events = await _parse_meta_events(platform, payload, runtime)
    if events:
        background_tasks.add_task(runtime.process_meta_events, events)
    return {"status": "ok", "events_queued": len(events)}


@router.post("/webhooks/telegram/escalation")
async def telegram_escalation_webhook(
    request: Request,
    runtime: Annotated[WebhookRuntime, Depends(get_webhook_runtime)],
    secret_header: Annotated[str | None, Header(alias=SECRET_TOKEN_HEADER)] = None,
) -> dict[str, str]:
    """Ingest raw Telegram Escalation Bot webhook updates."""
    return await _handle_telegram_webhook(
        request,
        secret_header,
        runtime.escalation_handler,
        bot_label="escalation",
    )


@router.post("/webhooks/telegram/business")
async def telegram_business_webhook(
    request: Request,
    runtime: Annotated[WebhookRuntime, Depends(get_webhook_runtime)],
    secret_header: Annotated[str | None, Header(alias=SECRET_TOKEN_HEADER)] = None,
) -> dict[str, str]:
    """Ingest raw Telegram Business Bot (Kifi Auto-Reply) webhook updates."""
    return await _handle_telegram_webhook(
        request,
        secret_header,
        runtime.business_handler,
        bot_label="business",
    )
