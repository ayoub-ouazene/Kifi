"""Async SQLAlchemy runtime stores and orchestration wiring for live webhooks."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from aiogram import Dispatcher
from redis.asyncio import Redis
from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.services.security import EncryptionError, decrypt_secret
from db.models import (
    Account,
    BusinessConnection,
    ContactAutoReplySetting,
    Escalation,
    Message,
    Persona,
    PersonaStatus,
    PlatformAutoReplySetting,
    ProcessedTelegramUpdate,
    ProcessedWebhookEvent,
    SocialConnection,
    SocialConnectionStatus,
    SocialProvider,
    SourcePlatform,
    TelegramLinkToken,
    User,
)
from live_adapters import (
    LiveMessagePipeline,
    MetaAuthMode,
    MetaGraphSender,
    OutboundSenderRegistry,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
    TelegramBusinessSender,
    WhatsAppCloudSender,
)
from live_adapters.config import settings as live_defaults
from live_adapters.interfaces import BurstDebouncer, ServerlessDebouncer
from live_adapters.schemas import (
    BusinessConnectionRecord,
    EscalationContext,
    IncomingMessageEvent,
)
from rag_bridge import RAGWebSocketBridge
from telegram_bot import (
    AccountLinkRequest,
    AutoReplyDecision,
    AutoReplyOverview,
    ContactKey,
    ContactRecord,
    ContactToggleStatus,
    EffectiveReplyDecision,
    EscalationActionResult,
    EscalationRecord,
    InvalidLinkTokenError,
    TelegramBotConfigError,
    TelegramEscalationBot,
    TelegramWebhookHandler,
    normalize_platform,
    resolve_effective_status,
)
from telegram_bot.storage import create_bot_fsm_storage, is_valid_redis_url

logger = logging.getLogger(__name__)

_PLATFORM_TO_SOURCE: dict[str, SourcePlatform] = {
    "telegram": SourcePlatform.telegram,
    "instagram": SourcePlatform.instagram,
    "messenger": SourcePlatform.facebook,
    "facebook": SourcePlatform.facebook,
    "whatsapp": SourcePlatform.whatsapp,
}

_SOURCE_TO_LIVE_PLATFORM: dict[SourcePlatform, str] = {
    SourcePlatform.telegram: "telegram",
    SourcePlatform.instagram: "instagram",
    SourcePlatform.facebook: "messenger",
    SourcePlatform.whatsapp: "whatsapp",
}


def _parse_uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    """Parse *value* into a ``uuid.UUID`` or return ``None`` if malformed."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return uuid.UUID(cleaned)
    except (ValueError, AttributeError, TypeError):
        return None


def _to_utc(dt: datetime | None) -> datetime | None:
    """Ensure a datetime is timezone-aware in UTC (normalizes SQLite values)."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _parse_bool_env(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable dynamically."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_float_env(name: str, default: float) -> float:
    """Parse a float environment variable dynamically."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _parse_int_env(name: str, default: int) -> int:
    """Parse an integer environment variable dynamically."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


async def _atomic_dedup_insert(
    session_factory: async_sessionmaker[AsyncSession],
    model_cls: type[ProcessedTelegramUpdate | ProcessedWebhookEvent],
    row_builder: Callable[[datetime], Any],
    *,
    ttl_seconds: float,
) -> bool:
    """Purge expired rows and atomically insert a dedup key, returning ``False`` on replay."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=max(1.0, ttl_seconds))
    async with session_factory() as session:
        await session.execute(delete(model_cls).where(model_cls.expires_at <= now))
        session.add(row_builder(expires_at))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return False
        return True


async def _select_active_persona_id(
    session: AsyncSession,
    workspace_id: uuid.UUID,
) -> uuid.UUID | None:
    """Select the primary active persona ID for *workspace_id*, preferring ready ones."""
    stmt = (
        select(Persona.id)
        .where(
            Persona.user_id == workspace_id,
            Persona.is_active.is_(True),
        )
        .order_by(
            case((Persona.status == PersonaStatus.ready, 0), else_=1),
            Persona.updated_at.desc(),
            Persona.created_at.desc(),
        )
    )
    return await session.scalar(stmt)


def _meta_social_providers(norm_platform: str) -> list[SocialProvider]:
    """Return valid ``SocialProvider`` enum members applicable to a Meta platform."""
    providers: list[SocialProvider] = []
    for candidate in ("meta", norm_platform):
        member = getattr(SocialProvider, candidate, None)
        if isinstance(member, SocialProvider) and member not in providers:
            providers.append(member)
    return providers


class DbAutoReplyControlStore:
    """Async SQLAlchemy implementation of :class:`~telegram_bot.auto_reply.AutoReplyControlStore`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the store with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    async def resolve_workspace_by_chat_id(self, telegram_chat_id: int) -> str | None:
        """Return the linked ``workspace_id`` for *telegram_chat_id*, or ``None``."""
        async with self._session_factory() as session:
            user_id = await session.scalar(
                select(User.id).where(User.telegram_chat_id == telegram_chat_id)
            )
            return str(user_id) if user_id is not None else None

    async def get_overview(self, workspace_id: str) -> AutoReplyOverview:
        """Return a snapshot of global, platform, and contact auto-reply state."""
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is None:
            return AutoReplyOverview(workspace_id=workspace_id)

        async with self._session_factory() as session:
            user = await session.get(User, ws_uuid)
            if user is None:
                return AutoReplyOverview(workspace_id=workspace_id)

            platform_rows = (
                await session.scalars(
                    select(PlatformAutoReplySetting).where(
                        PlatformAutoReplySetting.workspace_id == ws_uuid
                    )
                )
            ).all()
            platforms: dict[str, bool] = {
                normalize_platform(row.platform): bool(row.is_paused)
                for row in platform_rows
            }

            contact_rows = (
                await session.scalars(
                    select(ContactAutoReplySetting).where(
                        ContactAutoReplySetting.workspace_id == ws_uuid
                    )
                )
            ).all()
            contacts: list[ContactRecord] = []
            for row in contact_rows:
                rec = ContactRecord(
                    workspace_id=str(row.workspace_id),
                    platform=row.platform,
                    contact_id=row.contact_id,
                    display_name=row.display_name,
                    handle=row.handle,
                    status=row.status,  # type: ignore[arg-type]
                    paused_until=_to_utc(row.paused_until),
                )
                contacts.append(rec)
                platforms.setdefault(rec.platform, False)

            account_sources = (
                await session.scalars(
                    select(Account.source)
                    .join(Persona, Account.persona_id == Persona.id)
                    .where(Persona.user_id == ws_uuid)
                )
            ).all()
            for source in account_sources:
                live_plat = _SOURCE_TO_LIVE_PLATFORM.get(source)
                if live_plat is not None:
                    platforms.setdefault(live_plat, False)

            has_biz = await session.scalar(
                select(BusinessConnection.business_connection_id).where(
                    BusinessConnection.workspace_id == ws_uuid,
                    BusinessConnection.is_enabled.is_(True),
                )
            )
            if has_biz is not None:
                platforms.setdefault("telegram", False)

            contacts.sort(
                key=lambda c: (c.platform, c.display_name.lower(), c.contact_id)
            )
            return AutoReplyOverview(
                workspace_id=str(ws_uuid),
                global_paused=bool(user.global_auto_reply_paused),
                platform_paused=dict(sorted(platforms.items())),
                contacts=contacts,
            )

    async def set_global_paused(self, workspace_id: str, paused: bool) -> None:
        """Toggle global pause without overwriting platform or contact states."""
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is None:
            return
        async with self._session_factory() as session:
            user = await session.get(User, ws_uuid)
            if user is None:
                return
            user.global_auto_reply_paused = bool(paused)
            await session.commit()

    async def set_platform_paused(
        self, workspace_id: str, platform: str, paused: bool
    ) -> None:
        """Toggle one platform pause without overwriting contact states."""
        norm_platform = normalize_platform(platform)
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is None:
            return

        async with self._session_factory() as session:
            user_exists = await session.scalar(
                select(User.id).where(User.id == ws_uuid)
            )
            if user_exists is None:
                return
            row = await session.get(PlatformAutoReplySetting, (ws_uuid, norm_platform))
            if row is None:
                session.add(
                    PlatformAutoReplySetting(
                        workspace_id=ws_uuid,
                        platform=norm_platform,
                        is_paused=bool(paused),
                    )
                )
                try:
                    await session.commit()
                    return
                except IntegrityError:
                    await session.rollback()
                    row = await session.get(
                        PlatformAutoReplySetting, (ws_uuid, norm_platform)
                    )
            if row is not None:
                row.is_paused = bool(paused)
                row.updated_at = datetime.now(UTC)
                await session.commit()

    async def set_contact_status(
        self,
        key: ContactKey,
        status: ContactToggleStatus,
        *,
        display_name: str | None = None,
        handle: str | None = None,
        wa_id: str | None = None,
    ) -> ContactRecord:
        """Update only ``(workspace_id, platform, contact_id)`` status."""
        ws_uuid = _parse_uuid(key.workspace_id)
        if ws_uuid is None:
            return ContactRecord(
                workspace_id=key.workspace_id,
                platform=key.platform,
                contact_id=key.contact_id,
                display_name=display_name or key.contact_id,
                handle=handle,
                status=status,
                paused_until=None,
            )

        async with self._session_factory() as session:
            user_exists = await session.scalar(
                select(User.id).where(User.id == ws_uuid)
            )
            if user_exists is None:
                return ContactRecord(
                    workspace_id=key.workspace_id,
                    platform=key.platform,
                    contact_id=key.contact_id,
                    display_name=display_name or key.contact_id,
                    handle=handle,
                    status=status,
                    paused_until=None,
                )

            pk = (ws_uuid, key.platform, key.contact_id)
            row = await session.get(ContactAutoReplySetting, pk)
            if row is None:
                row = ContactAutoReplySetting(
                    workspace_id=ws_uuid,
                    platform=key.platform,
                    contact_id=key.contact_id,
                    wa_id=wa_id,
                    display_name=display_name or key.contact_id,
                    handle=handle,
                    status=status,
                    paused_until=None,
                )
                session.add(row)
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    row = await session.get(ContactAutoReplySetting, pk)
                    if row is None:
                        raise
                    row.status = status
                    row.paused_until = None
                    row.updated_at = datetime.now(UTC)
                    await session.commit()
            else:
                row.status = status
                row.paused_until = None
                if display_name:
                    row.display_name = display_name
                if handle is not None:
                    row.handle = handle
                if wa_id is not None:
                    row.wa_id = wa_id
                row.updated_at = datetime.now(UTC)
                await session.commit()

            return ContactRecord(
                workspace_id=str(row.workspace_id),
                platform=row.platform,
                contact_id=row.contact_id,
                display_name=row.display_name,
                handle=row.handle,
                status=row.status,  # type: ignore[arg-type]
                paused_until=_to_utc(row.paused_until),
            )

    async def upsert_contact_metadata(
        self,
        *,
        workspace_id: str,
        platform: str,
        contact_id: str,
        display_name: str,
        handle: str | None = None,
        wa_id: str | None = None,
    ) -> None:
        """Create or refresh contact display metadata without overriding pause state."""
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is None:
            return
        norm_plat = normalize_platform(platform)
        async with self._session_factory() as session:
            user_exists = await session.scalar(
                select(User.id).where(User.id == ws_uuid)
            )
            if user_exists is None:
                return
            pk = (ws_uuid, norm_plat, contact_id)
            row = await session.get(ContactAutoReplySetting, pk)
            if row is None:
                session.add(
                    ContactAutoReplySetting(
                        workspace_id=ws_uuid,
                        platform=norm_plat,
                        contact_id=contact_id,
                        wa_id=wa_id,
                        display_name=display_name or contact_id,
                        handle=handle,
                        status="active",
                    )
                )
                try:
                    await session.commit()
                    return
                except IntegrityError:
                    await session.rollback()
                    row = await session.get(ContactAutoReplySetting, pk)
            if row is not None:
                if display_name and row.display_name != display_name:
                    row.display_name = display_name
                if handle is not None:
                    row.handle = handle
                if wa_id is not None:
                    row.wa_id = wa_id
                row.updated_at = datetime.now(UTC)
                await session.commit()

    async def can_auto_reply(
        self, key: ContactKey, now: datetime | None = None
    ) -> EffectiveReplyDecision:
        """Evaluate 3-level effective auto-reply permission for *key*."""
        ws_uuid = _parse_uuid(key.workspace_id)
        if ws_uuid is None:
            return EffectiveReplyDecision(
                allowed=False,
                reason="global_paused",
                saved_contact_status="active",
            )

        async with self._session_factory() as session:
            user = await session.get(User, ws_uuid)
            if user is None:
                return EffectiveReplyDecision(
                    allowed=False,
                    reason="global_paused",
                    saved_contact_status="active",
                )

            plat_row = await session.get(
                PlatformAutoReplySetting, (ws_uuid, key.platform)
            )
            contact_row = await session.get(
                ContactAutoReplySetting, (ws_uuid, key.platform, key.contact_id)
            )
            contact_rec: ContactRecord | None = None
            if contact_row is not None:
                contact_rec = ContactRecord(
                    workspace_id=str(contact_row.workspace_id),
                    platform=contact_row.platform,
                    contact_id=contact_row.contact_id,
                    display_name=contact_row.display_name,
                    handle=contact_row.handle,
                    status=contact_row.status,  # type: ignore[arg-type]
                    paused_until=_to_utc(contact_row.paused_until),
                )

            return resolve_effective_status(
                global_paused=bool(user.global_auto_reply_paused),
                platform_paused={
                    key.platform: bool(plat_row.is_paused)
                    if plat_row is not None
                    else False
                },
                platform=key.platform,
                contact=contact_rec,
                now=now,
            )


class DbEscalationStateStore:
    """Async SQLAlchemy implementation of :class:`~telegram_bot.state.EscalationStateStore`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the store with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    @staticmethod
    def _row_to_record(row: Escalation) -> EscalationRecord:
        return EscalationRecord(
            escalation_id=str(row.id),
            workspace_id=str(row.workspace_id),
            platform=row.platform,
            contact_id=row.contact_id,
            contact_name=row.contact_name,
            owner_chat_id=int(row.owner_chat_id),
            alert_chat_id=int(
                row.alert_chat_id
                if row.alert_chat_id is not None
                else row.owner_chat_id
            ),
            alert_message_id=int(row.alert_message_id or 0),
            alert_html_text=row.alert_html_text or "",
            status=row.status,  # type: ignore[arg-type]
            resolved_action=row.resolved_action,  # type: ignore[arg-type]
            custom_reply_text=row.custom_reply_text,
            auto_reply_message_id=row.auto_reply_message_id,
            auto_reply_decided=bool(row.auto_reply_decided),
            auto_reply_keep=row.auto_reply_keep,
        )

    @staticmethod
    def _apply_record(row: Escalation, record: EscalationRecord) -> None:
        row.platform = record.platform
        row.contact_id = record.contact_id
        row.contact_name = record.contact_name
        row.owner_chat_id = record.owner_chat_id
        row.alert_chat_id = record.alert_chat_id
        row.alert_message_id = record.alert_message_id
        row.alert_html_text = record.alert_html_text
        row.status = record.status
        row.resolved_action = record.resolved_action
        row.custom_reply_text = record.custom_reply_text
        row.auto_reply_message_id = record.auto_reply_message_id
        row.auto_reply_decided = bool(record.auto_reply_decided)
        row.auto_reply_keep = record.auto_reply_keep
        if record.status == "resolved" and row.resolved_at is None:
            row.resolved_at = datetime.now(UTC)

    async def save(self, record: EscalationRecord) -> None:
        """Persist a newly created escalation record or enrich an existing context row."""
        esc_uuid = _parse_uuid(record.escalation_id)
        ws_uuid = _parse_uuid(record.workspace_id)
        if esc_uuid is None or ws_uuid is None:
            logger.warning(
                "Invalid UUID saving escalation record id=%r workspace=%r",
                record.escalation_id,
                record.workspace_id,
            )
            return

        async with self._session_factory() as session:
            existing = await session.get(Escalation, esc_uuid)
            if existing is not None:
                self._apply_record(existing, record)
                await session.commit()
                return

            row = Escalation(
                id=esc_uuid,
                workspace_id=ws_uuid,
                owner_chat_id=record.owner_chat_id,
                platform=record.platform,
                contact_id=record.contact_id,
                contact_name=record.contact_name,
                reason="Escalated for human review",
                confidence=0.0,
                alert_chat_id=record.alert_chat_id,
                alert_message_id=record.alert_message_id,
                alert_html_text=record.alert_html_text,
                status=record.status,
                resolved_action=record.resolved_action,
                custom_reply_text=record.custom_reply_text,
                auto_reply_message_id=record.auto_reply_message_id,
                auto_reply_decided=bool(record.auto_reply_decided),
                auto_reply_keep=record.auto_reply_keep,
                resolved_at=datetime.now(UTC) if record.status == "resolved" else None,
            )
            session.add(row)
            await session.commit()

    async def get(self, escalation_id: str) -> EscalationRecord | None:
        """Fetch an escalation record by ID, or ``None`` if absent."""
        esc_uuid = _parse_uuid(escalation_id)
        if esc_uuid is None:
            return None
        async with self._session_factory() as session:
            row = await session.get(Escalation, esc_uuid)
            return self._row_to_record(row) if row is not None else None

    async def update(self, record: EscalationRecord) -> None:
        """Persist updated fields for an existing escalation record."""
        esc_uuid = _parse_uuid(record.escalation_id)
        if esc_uuid is None:
            return
        async with self._session_factory() as session:
            row = await session.get(Escalation, esc_uuid)
            if row is None:
                return
            self._apply_record(row, record)
            await session.commit()

    async def save_context(self, context: EscalationContext) -> None:
        """Persist routing context emitted by ``LiveMessagePipeline`` on escalation."""
        esc_uuid = _parse_uuid(context.escalation_id)
        ws_uuid = _parse_uuid(context.workspace_id)
        if esc_uuid is None or ws_uuid is None:
            logger.warning(
                "Invalid UUID saving escalation context id=%r workspace=%r",
                context.escalation_id,
                context.workspace_id,
            )
            return

        async with self._session_factory() as session:
            user = await session.get(User, ws_uuid)
            if user is None:
                logger.warning(
                    "Workspace user %s not found when saving escalation context %s",
                    context.workspace_id,
                    context.escalation_id,
                )
                return

            contact_row = await session.get(
                ContactAutoReplySetting,
                (ws_uuid, context.platform, context.contact_id),
            )
            contact_name = (
                contact_row.display_name
                if contact_row is not None
                else context.contact_id
            )
            persona_id = await _select_active_persona_id(session, ws_uuid)

            existing = await session.get(Escalation, esc_uuid)
            if existing is not None:
                existing.account_id = context.account_id
                existing.suggested_draft = context.suggested_draft
                if existing.persona_id is None:
                    existing.persona_id = persona_id
                await session.commit()
                return

            session.add(
                Escalation(
                    id=esc_uuid,
                    workspace_id=ws_uuid,
                    persona_id=persona_id,
                    owner_chat_id=int(user.telegram_chat_id or 0),
                    platform=context.platform,
                    account_id=context.account_id,
                    contact_id=context.contact_id,
                    contact_name=contact_name,
                    reason="Escalated by RAG pipeline",
                    confidence=0.0,
                    suggested_draft=context.suggested_draft,
                    status="pending",
                )
            )
            await session.commit()

    async def get_context(self, escalation_id: str) -> EscalationContext | None:
        """Reconstruct :class:`EscalationContext` for outbound reply delivery."""
        esc_uuid = _parse_uuid(escalation_id)
        if esc_uuid is None:
            return None
        async with self._session_factory() as session:
            row = await session.get(Escalation, esc_uuid)
            if row is None or not row.account_id:
                return None
            return EscalationContext(
                escalation_id=str(row.id),
                workspace_id=str(row.workspace_id),
                platform=row.platform,  # type: ignore[arg-type]
                account_id=row.account_id,
                contact_id=row.contact_id,
                suggested_draft=row.suggested_draft,
            )


class DbTelegramUpdateDedupStore:
    """Async SQLAlchemy implementation of :class:`~telegram_bot.webhook.TelegramUpdateDedupStore`."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        ttl_seconds: float = 86_400.0,
    ) -> None:
        """Initialize the deduplication store with a session factory and TTL."""
        self._session_factory = session_factory
        self._ttl_seconds = max(1.0, ttl_seconds)

    async def mark_seen_if_new(self, bot_name: str, update_id: int) -> bool:
        """Atomically record ``(bot_name, update_id)``; return ``False`` if seen."""
        norm_bot = bot_name.strip().lower()
        uid = int(update_id)
        return await _atomic_dedup_insert(
            self._session_factory,
            ProcessedTelegramUpdate,
            lambda expires_at: ProcessedTelegramUpdate(
                bot_name=norm_bot,
                update_id=uid,
                expires_at=expires_at,
            ),
            ttl_seconds=self._ttl_seconds,
        )


class DbWebhookDeduplicationStore:
    """Async SQLAlchemy implementation of :class:`~live_adapters.interfaces.DeduplicationStore`."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        ttl_seconds: float = 3600.0,
    ) -> None:
        """Initialize the Meta webhook deduplication store with a session factory and TTL."""
        self._session_factory = session_factory
        self._ttl_seconds = max(1.0, ttl_seconds)

    async def mark_seen_if_new(
        self, platform: str, account_id: str, message_id: str
    ) -> bool:
        """Return ``True`` on first sighting; ``False`` if already seen."""
        norm_plat = platform.strip().lower()
        return await _atomic_dedup_insert(
            self._session_factory,
            ProcessedWebhookEvent,
            lambda expires_at: ProcessedWebhookEvent(
                platform=norm_plat,
                account_id=account_id,
                message_id=message_id,
                expires_at=expires_at,
            ),
            ttl_seconds=self._ttl_seconds,
        )


class DbBusinessConnectionStore:
    """Async SQLAlchemy implementation of :class:`~live_adapters.interfaces.BusinessConnectionStore`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the store with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    @staticmethod
    def _row_to_record(row: BusinessConnection) -> BusinessConnectionRecord:
        return BusinessConnectionRecord(
            business_connection_id=row.business_connection_id,
            workspace_id=str(row.workspace_id),
            owner_user_id=int(row.owner_user_id),
            user_chat_id=int(row.user_chat_id),
            is_enabled=bool(row.is_enabled),
            can_reply=bool(row.can_reply),
            rights=dict(row.rights or {}),
        )

    async def upsert_connection(self, record: BusinessConnectionRecord) -> None:
        """Insert or update a Telegram Business Bot connection record."""
        ws_uuid = _parse_uuid(record.workspace_id)
        if ws_uuid is None:
            logger.warning(
                "Ignoring BusinessConnection upsert with invalid workspace_id=%r",
                record.workspace_id,
            )
            return

        async with self._session_factory() as session:
            existing = await session.get(
                BusinessConnection, record.business_connection_id
            )
            if existing is None:
                session.add(
                    BusinessConnection(
                        business_connection_id=record.business_connection_id,
                        workspace_id=ws_uuid,
                        owner_user_id=record.owner_user_id,
                        user_chat_id=record.user_chat_id,
                        is_enabled=record.is_enabled,
                        can_reply=record.can_reply,
                        rights=dict(record.rights),
                    )
                )
                try:
                    await session.commit()
                    return
                except IntegrityError:
                    await session.rollback()
                    existing = await session.get(
                        BusinessConnection, record.business_connection_id
                    )
            if existing is not None:
                existing.workspace_id = ws_uuid
                existing.owner_user_id = record.owner_user_id
                existing.user_chat_id = record.user_chat_id
                existing.is_enabled = record.is_enabled
                existing.can_reply = record.can_reply
                existing.rights = dict(record.rights)
                existing.updated_at = datetime.now(UTC)
                await session.commit()

    async def get_connection(
        self, business_connection_id: str
    ) -> BusinessConnectionRecord | None:
        """Return the stored record for *business_connection_id*, or ``None``."""
        async with self._session_factory() as session:
            row = await session.get(BusinessConnection, business_connection_id)
            return self._row_to_record(row) if row is not None else None

    async def get_connection_by_user_chat_id(
        self, user_chat_id: int
    ) -> BusinessConnectionRecord | None:
        """Return the latest stored record for an owner's *user_chat_id*, if any."""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(BusinessConnection)
                .where(BusinessConnection.user_chat_id == user_chat_id)
                .order_by(BusinessConnection.updated_at.desc())
            )
            return self._row_to_record(row) if row is not None else None

    async def resolve_owner_workspace(
        self, owner_user_id: int, user_chat_id: int
    ) -> str | None:
        """Resolve owning Kifi ``workspace_id`` from Telegram owner/chat IDs."""
        async with self._session_factory() as session:
            user_id = await session.scalar(
                select(User.id).where(
                    or_(
                        User.telegram_chat_id == user_chat_id,
                        User.telegram_chat_id == owner_user_id,
                    )
                )
            )
            if user_id is not None:
                return str(user_id)

            conn_ws = await session.scalar(
                select(BusinessConnection.workspace_id)
                .where(
                    or_(
                        BusinessConnection.user_chat_id == user_chat_id,
                        BusinessConnection.owner_user_id == owner_user_id,
                    )
                )
                .order_by(BusinessConnection.updated_at.desc())
            )
            if conn_ws is not None:
                return str(conn_ws)

            tg_user_id = await session.scalar(
                select(SocialConnection.user_id)
                .where(
                    SocialConnection.provider == SocialProvider.telegram,
                    SocialConnection.external_user_id == str(owner_user_id),
                    SocialConnection.status == SocialConnectionStatus.active,
                )
                .order_by(SocialConnection.updated_at.desc())
            )
            return str(tg_user_id) if tg_user_id is not None else None


class DbAccountResolver:
    """Async SQLAlchemy implementation of :class:`~live_adapters.interfaces.AccountResolver`."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Settings | None = None,
        encryption_key: str | None = None,
    ) -> None:
        """Initialize account resolver with DB session factory and encryption settings."""
        self._session_factory = session_factory
        self._settings = settings
        self._encryption_key = encryption_key

    def _get_encryption_key(self) -> str:
        if self._encryption_key:
            return self._encryption_key
        if self._settings is not None and self._settings.credentials_encryption_key:
            return self._settings.credentials_encryption_key
        return get_settings().credentials_encryption_key

    async def resolve_account(
        self, platform: str, account_id: str
    ) -> tuple[str, str] | None:
        """Return ``(workspace_id, persona_id)`` or ``None`` if unmapped."""
        norm_plat = platform.strip().lower()
        cleaned_acc = account_id.strip()
        if not cleaned_acc or norm_plat not in _PLATFORM_TO_SOURCE:
            return None

        async with self._session_factory() as session:
            if norm_plat == "telegram":
                conn = await session.scalar(
                    select(BusinessConnection).where(
                        BusinessConnection.business_connection_id == cleaned_acc,
                        BusinessConnection.is_enabled.is_(True),
                    )
                )
                if conn is not None:
                    persona_id = await _select_active_persona_id(
                        session, conn.workspace_id
                    )
                    if persona_id is not None:
                        return str(conn.workspace_id), str(persona_id)

            source = _PLATFORM_TO_SOURCE[norm_plat]
            acc_uuid = _parse_uuid(cleaned_acc)
            stmt = (
                select(Persona.user_id, Persona.id)
                .join(Account, Account.persona_id == Persona.id)
                .where(
                    Account.source == source,
                    Persona.is_active.is_(True),
                )
                .order_by(
                    case((Persona.status == PersonaStatus.ready, 0), else_=1),
                    Account.created_at.desc(),
                )
            )
            if acc_uuid is not None:
                stmt = stmt.where(
                    or_(Account.acc_id == acc_uuid, Account.acc_name == cleaned_acc)
                )
            else:
                stmt = stmt.where(Account.acc_name == cleaned_acc)

            row = (await session.execute(stmt)).first()
            if row is not None:
                return str(row[0]), str(row[1])

            providers = _meta_social_providers(norm_plat)
            if providers:
                conn_user_id = await session.scalar(
                    select(SocialConnection.user_id)
                    .where(
                        SocialConnection.provider.in_(providers),
                        SocialConnection.external_user_id == cleaned_acc,
                        SocialConnection.status == SocialConnectionStatus.active,
                    )
                    .order_by(SocialConnection.updated_at.desc())
                )
                if conn_user_id is not None:
                    persona_id = await _select_active_persona_id(session, conn_user_id)
                    if persona_id is not None:
                        return str(conn_user_id), str(persona_id)

            return None

    async def _find_social_connection(
        self,
        session: AsyncSession,
        ws_uuid: uuid.UUID,
        norm_platform: str,
        account_id: str,
    ) -> SocialConnection | None:
        """Look up active ``SocialConnection`` matching *(ws_uuid, norm_platform, account_id)*."""
        if norm_platform == "telegram":
            return await session.scalar(
                select(SocialConnection)
                .where(
                    SocialConnection.user_id == ws_uuid,
                    SocialConnection.provider == SocialProvider.telegram,
                    SocialConnection.status == SocialConnectionStatus.active,
                )
                .order_by(SocialConnection.updated_at.desc())
            )

        providers = _meta_social_providers(norm_platform)
        if not providers:
            return None

        exact = await session.scalar(
            select(SocialConnection)
            .where(
                SocialConnection.user_id == ws_uuid,
                SocialConnection.provider.in_(providers),
                SocialConnection.external_user_id == account_id,
                SocialConnection.status == SocialConnectionStatus.active,
            )
            .order_by(SocialConnection.updated_at.desc())
        )
        if exact is not None:
            return exact

        return await session.scalar(
            select(SocialConnection)
            .where(
                SocialConnection.user_id == ws_uuid,
                SocialConnection.provider.in_(providers),
                SocialConnection.status == SocialConnectionStatus.active,
            )
            .order_by(SocialConnection.updated_at.desc())
        )

    async def get_outbound_token(
        self, workspace_id: str, platform: str, account_id: str
    ) -> str | None:
        """Return the decrypted outbound API access token or env override if available."""
        norm_plat = platform.strip().lower()
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is not None:
            async with self._session_factory() as session:
                conn = await self._find_social_connection(
                    session, ws_uuid, norm_plat, account_id
                )
                if conn is not None:
                    ciphertext = conn.encrypted_access_token or (
                        conn.encrypted_session_string
                        if norm_plat == "telegram"
                        else None
                    )
                    if ciphertext:
                        enc_key = self._get_encryption_key()
                        if not enc_key:
                            logger.warning(
                                "Cannot decrypt outbound token: CREDENTIALS_ENCRYPTION_KEY is empty"
                            )
                            return None
                        try:
                            return decrypt_secret(ciphertext, enc_key)
                        except EncryptionError as exc:
                            logger.warning(
                                "Failed to decrypt outbound token for workspace=%s platform=%s: %s",
                                workspace_id,
                                norm_plat,
                                exc,
                            )
                            return None

        return self._resolve_env_token_override(norm_plat, account_id)

    @staticmethod
    def _resolve_env_token_override(norm_plat: str, account_id: str) -> str | None:
        """Resolve optional local/test outbound access token overrides from environment."""
        if norm_plat == "whatsapp":
            test_pn = (
                os.getenv("WHATSAPP_TEST_PHONE_NUMBER_ID")
                or live_defaults.whatsapp_test_phone_number_id
                or ""
            ).strip()
            test_tok = (
                os.getenv("WHATSAPP_TEST_ACCESS_TOKEN")
                or live_defaults.whatsapp_test_access_token
                or ""
            ).strip()
            if test_tok and (not test_pn or test_pn == account_id):
                return test_tok
            return os.getenv("META_WHATSAPP_ACCESS_TOKEN", "").strip() or None
        if norm_plat in {"messenger", "facebook"}:
            return (
                os.getenv("META_MESSENGER_ACCESS_TOKEN", "").strip()
                or os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
                or None
            )
        if norm_plat == "instagram":
            return os.getenv("META_INSTAGRAM_ACCESS_TOKEN", "").strip() or None
        return None

    async def get_meta_auth_mode(
        self, workspace_id: str, platform: str, account_id: str
    ) -> MetaAuthMode:
        """Return Meta auth mode from connection metadata or platform default."""
        norm_plat = platform.strip().lower()
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is not None:
            async with self._session_factory() as session:
                conn = await self._find_social_connection(
                    session, ws_uuid, norm_plat, account_id
                )
                if conn is not None and conn.granted_scope:
                    scope = conn.granted_scope.strip()
                    if scope.startswith("{"):
                        try:
                            meta = json.loads(scope)
                            mode = (
                                meta.get("meta_auth_mode") or meta.get("auth_mode")
                                if isinstance(meta, dict)
                                else None
                            )
                            if mode in {
                                "instagram_login",
                                "facebook_page",
                                "unified_login",
                            }:
                                return mode  # type: ignore[return-value]
                        except ValueError:
                            pass
                    if "unified_login" in scope:
                        return "unified_login"
                    if "facebook_page" in scope:
                        return "facebook_page"
                    if "instagram_login" in scope:
                        return "instagram_login"
        return "instagram_login" if norm_plat == "instagram" else "facebook_page"


class DbConversationHistoryProvider:
    """Async SQLAlchemy implementation of :class:`~live_adapters.interfaces.ConversationHistoryProvider`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the provider with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    async def get_recent_history(
        self, key: ContactKey, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return up to *limit* turns ordered oldest-to-newest with ISO 8601 timestamps."""
        ws_uuid = _parse_uuid(key.workspace_id)
        source = _PLATFORM_TO_SOURCE.get(key.platform)
        if ws_uuid is None or source is None or limit <= 0:
            return []

        async with self._session_factory() as session:
            candidate_ids = [key.contact_id]
            if key.platform == "whatsapp":
                contact_row = await session.get(
                    ContactAutoReplySetting,
                    (ws_uuid, key.platform, key.contact_id),
                )
                if (
                    contact_row is not None
                    and contact_row.wa_id
                    and contact_row.wa_id not in candidate_ids
                ):
                    candidate_ids.append(contact_row.wa_id)

            stmt = (
                select(Message)
                .join(Account, Message.acc_id == Account.acc_id)
                .join(Persona, Account.persona_id == Persona.id)
                .where(
                    Persona.user_id == ws_uuid,
                    Account.source == source,
                    Message.conversation_id.in_(candidate_ids),
                )
                .order_by(Message.sent_at.desc(), Message.message_id.desc())
                .limit(limit)
            )
            rows = list((await session.scalars(stmt)).all())

        rows.reverse()
        return [
            {
                "sender": row.sender_name,
                "text": row.message,
                "timestamp": (_to_utc(row.sent_at) or datetime.now(UTC)).isoformat(),
            }
            for row in rows
        ]


class DbTelegramChatIdProvider:
    """Async SQLAlchemy implementation of :class:`~live_adapters.interfaces.TelegramChatIdProvider`."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the provider with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    async def get_linked_chat_id(self, workspace_id: str) -> int | None:
        """Return the linked Telegram ``chat_id`` for *workspace_id*, or ``None``."""
        ws_uuid = _parse_uuid(workspace_id)
        if ws_uuid is None:
            return None
        async with self._session_factory() as session:
            chat_id = await session.scalar(
                select(User.telegram_chat_id).where(User.id == ws_uuid)
            )
            return int(chat_id) if chat_id is not None else None


class DbTelegramLinkHandler:
    """One-time SHA-256 token verification binding a user's Telegram chat to Kifi."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Initialize the link handler with an async SQLAlchemy session factory."""
        self._session_factory = session_factory

    async def link_account(self, req: AccountLinkRequest) -> bool:
        """Validate *req.token* and bind ``User.telegram_chat_id`` & ``telegram_username``.

        Raises:
            InvalidLinkTokenError: If the token is missing, malformed, expired,
                already consumed, or conflicts with another linked user.
        """
        raw_token = (req.token or "").strip()
        if not raw_token:
            raise InvalidLinkTokenError("Linking token is missing.")

        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        now = datetime.now(UTC)

        async with self._session_factory() as session:
            link_row = await session.get(TelegramLinkToken, token_hash)
            if link_row is None:
                raise InvalidLinkTokenError("Linking token is invalid or expired.")
            if link_row.used_at is not None:
                raise InvalidLinkTokenError("Linking token has already been used.")

            expires_at = _to_utc(link_row.expires_at)
            if expires_at is None or expires_at <= now:
                raise InvalidLinkTokenError("Linking token has expired.")

            user = await session.get(User, link_row.user_id)
            if user is None or not user.is_active:
                raise InvalidLinkTokenError("Target user account is unavailable.")

            claim_res = await session.execute(
                update(TelegramLinkToken)
                .where(
                    TelegramLinkToken.token == token_hash,
                    TelegramLinkToken.used_at.is_(None),
                )
                .values(used_at=now)
            )
            if claim_res.rowcount != 1:
                await session.rollback()
                raise InvalidLinkTokenError("Linking token has already been used.")

            user.telegram_chat_id = req.telegram_chat_id
            user.telegram_username = (
                req.telegram_username.strip().lstrip("@") or None
                if req.telegram_username
                else None
            )
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise InvalidLinkTokenError(
                    "This Telegram chat is already linked to another account."
                ) from exc
            return True

    async def __call__(self, req: AccountLinkRequest) -> bool:
        """Invoke :meth:`link_account` so the instance works directly as a callback."""
        return await self.link_account(req)


@dataclass
class WebhookRuntime:
    """Bundled live webhook pipeline, DB-backed stores, and Telegram bot handlers.

    Note:
        Uses ``SlidingWindowDebouncer`` by default for burst merging on
        persistent servers; ``process_meta_events`` runs inside FastAPI
        ``BackgroundTasks`` and ``close()`` cancels any pending debounce timers
        cleanly during application shutdown.
    """

    session_factory: async_sessionmaker[AsyncSession]
    account_resolver: DbAccountResolver
    business_connection_store: DbBusinessConnectionStore
    dedup_store: DbWebhookDeduplicationStore
    telegram_dedup_store: DbTelegramUpdateDedupStore
    control_store: DbAutoReplyControlStore
    escalation_store: DbEscalationStateStore
    history_provider: DbConversationHistoryProvider
    telegram_chat_id_provider: DbTelegramChatIdProvider
    link_handler: DbTelegramLinkHandler
    sender_registry: OutboundSenderRegistry
    pipeline: LiveMessagePipeline
    escalation_bot: TelegramEscalationBot | None = None
    business_adapter: TelegramBusinessBotAdapter | None = None
    escalation_handler: TelegramWebhookHandler | None = None
    business_handler: TelegramWebhookHandler | None = None
    owned_clients: list[httpx.AsyncClient] = field(default_factory=list)

    async def on_link_account(self, req: AccountLinkRequest) -> bool:
        """Bind a Telegram chat via SHA-256 hashed :class:`TelegramLinkToken`."""
        return await self.link_handler.link_account(req)

    async def _on_business_link_account(self, req: AccountLinkRequest) -> bool:
        """Link adapter for Business Bot ``/start`` returning ``False`` on bad tokens."""
        try:
            return await self.link_handler.link_account(req)
        except InvalidLinkTokenError:
            return False

    async def on_escalation_created(self, context: EscalationContext) -> None:
        """Persist :class:`EscalationContext` so Approve/Edit survive restarts."""
        await self.escalation_store.save_context(context)

    async def on_escalation_action(self, result: EscalationActionResult) -> None:
        """Route Telegram Escalation Approve/Edit/Take Over back through the pipeline."""
        context = await self.escalation_store.get_context(result.escalation_id)
        if context is None:
            logger.warning(
                "No persisted EscalationContext found for escalation_id=%s",
                result.escalation_id,
            )
            return
        await self.pipeline.handle_escalation_action(result, context)

    async def on_auto_reply_decision(self, decision: AutoReplyDecision) -> None:
        """Persist post-action Continue/Stop Auto-Reply preference for a contact."""
        next_status: ContactToggleStatus = (
            "active" if decision.keep_auto_reply else "paused_manual"
        )
        await self.control_store.set_contact_status(
            ContactKey(
                workspace_id=decision.workspace_id,
                platform=decision.platform,
                contact_id=decision.contact_id,
            ),
            next_status,
        )
        logger.info(
            "Updated auto-reply contact (%s, %s, %s) -> %s",
            decision.workspace_id,
            decision.platform,
            decision.contact_id,
            next_status,
        )

    async def ingest_meta_event(self, event: IncomingMessageEvent) -> bool:
        """Upsert contact metadata and ingest one Meta DM event into the pipeline."""
        raw_wa_id = event.raw_metadata.get("wa_id")
        wa_id = str(raw_wa_id).strip() if raw_wa_id else None
        await self.control_store.upsert_contact_metadata(
            workspace_id=event.workspace_id,
            platform=event.platform,
            contact_id=event.contact_id,
            display_name=event.contact_name,
            wa_id=wa_id,
        )
        return await self.pipeline.handle_incoming(event)

    async def process_meta_events(self, events: list[IncomingMessageEvent]) -> None:
        """Process a batch of parsed Meta webhook events inside a background task."""
        for event in events:
            try:
                await self.ingest_meta_event(event)
            except Exception:
                logger.exception(
                    "Failed processing Meta webhook event platform=%s message_id=%s",
                    event.platform,
                    event.message_id,
                )

    async def close(self) -> None:
        """Shut down debouncers, Telegram webhook handlers, and owned HTTP clients."""
        try:
            await self.pipeline.shutdown()
        finally:
            try:
                if self.escalation_handler is not None:
                    await self.escalation_handler.close()
                elif self.escalation_bot is not None:
                    await self.escalation_bot.stop()
            finally:
                try:
                    if self.business_handler is not None:
                        await self.business_handler.close()
                    elif self.business_adapter is not None:
                        await self.business_adapter.stop()
                finally:
                    if self.escalation_bot is not None:
                        storage = getattr(
                            self.escalation_bot.dispatcher, "storage", None
                        )
                        close_fn = getattr(storage, "close", None)
                        if close_fn is not None:
                            await close_fn()
                    clients = list(self.owned_clients)
                    self.owned_clients.clear()
                    for client in clients:
                        await client.aclose()


def build_webhook_runtime(
    session_factory: async_sessionmaker[AsyncSession],
    rag_bridge: RAGWebSocketBridge,
    settings: Settings | None = None,
    *,
    redis_enabled: bool | None = None,
) -> WebhookRuntime:
    """Construct the async SQLAlchemy stores, pipeline, and optional Telegram handlers."""
    resolved_settings = settings if settings is not None else get_settings()

    account_resolver = DbAccountResolver(
        session_factory,
        settings=resolved_settings,
    )
    business_connection_store = DbBusinessConnectionStore(session_factory)
    dedup_store = DbWebhookDeduplicationStore(session_factory)
    telegram_dedup_store = DbTelegramUpdateDedupStore(session_factory)
    control_store = DbAutoReplyControlStore(session_factory)
    escalation_store = DbEscalationStateStore(session_factory)
    history_provider = DbConversationHistoryProvider(session_factory)
    telegram_chat_id_provider = DbTelegramChatIdProvider(session_factory)
    link_handler = DbTelegramLinkHandler(session_factory)

    meta_client = httpx.AsyncClient(timeout=15.0)
    sender_registry = OutboundSenderRegistry()
    sender_registry.register(
        "messenger",
        MetaGraphSender(
            platform="messenger",
            account_resolver=account_resolver,
            client=meta_client,
        ),
    )
    sender_registry.register(
        "instagram",
        MetaGraphSender(
            platform="instagram",
            account_resolver=account_resolver,
            client=meta_client,
        ),
    )
    sender_registry.register(
        "whatsapp",
        WhatsAppCloudSender(
            account_resolver=account_resolver,
            client=meta_client,
        ),
    )

    biz_token = (
        getattr(resolved_settings, "telegram_business_bot_token", None)
        or os.getenv("TELEGRAM_BUSINESS_BOT_TOKEN", "").strip()
        or None
    )
    sender_registry.register(
        "telegram",
        TelegramBusinessSender(bot_token=biz_token or ""),
    )

    debounce_seconds = _parse_float_env(
        "LIVE_DEBOUNCE_SECONDS", live_defaults.live_debounce_seconds
    )
    max_burst_messages = _parse_int_env(
        "LIVE_MAX_BURST_MESSAGES", live_defaults.live_max_burst_messages
    )
    use_redis = (
        redis_enabled
        if redis_enabled is not None
        else (
            not resolved_settings.use_in_memory_state_store
            and is_valid_redis_url(resolved_settings.redis_url)
        )
    )
    is_serverless = _parse_bool_env("VERCEL", False) or _parse_bool_env(
        "LIVE_SERVERLESS_MODE", False
    )
    debounce_mode = os.getenv("LIVE_DEBOUNCE_MODE", "").strip().lower()
    use_serverless_debouncer = debounce_mode in {"serverless", "inline"} or (
        debounce_mode != "timer" and is_serverless
    )

    debouncer: BurstDebouncer
    if use_serverless_debouncer:
        burst_redis = (
            Redis.from_url(resolved_settings.redis_url, decode_responses=True)
            if (
                use_redis
                and debounce_mode != "inline"
                and is_valid_redis_url(resolved_settings.redis_url)
            )
            else None
        )
        debouncer = ServerlessDebouncer(
            debounce_seconds=debounce_seconds,
            max_burst_messages=max_burst_messages,
            redis_client=burst_redis,
            owns_redis=burst_redis is not None,
        )
    else:
        debouncer = SlidingWindowDebouncer(
            debounce_seconds=debounce_seconds,
            max_burst_messages=max_burst_messages,
        )

    pipeline = LiveMessagePipeline(
        account_resolver=account_resolver,
        dedup_store=dedup_store,
        control_store=control_store,
        history_provider=history_provider,
        debouncer=debouncer,
        sender_registry=sender_registry,
        rag_bridge=rag_bridge,
        escalation_bot=None,
        telegram_chat_id_provider=telegram_chat_id_provider,
        on_escalation_created=None,
    )

    runtime = WebhookRuntime(
        session_factory=session_factory,
        account_resolver=account_resolver,
        business_connection_store=business_connection_store,
        dedup_store=dedup_store,
        telegram_dedup_store=telegram_dedup_store,
        control_store=control_store,
        escalation_store=escalation_store,
        history_provider=history_provider,
        telegram_chat_id_provider=telegram_chat_id_provider,
        link_handler=link_handler,
        sender_registry=sender_registry,
        pipeline=pipeline,
        owned_clients=[meta_client],
    )
    pipeline._on_escalation_created = runtime.on_escalation_created

    delete_on_shutdown = _parse_bool_env("TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN", False)

    esc_token = (
        getattr(resolved_settings, "telegram_bot_token", None)
        or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        or None
    )
    esc_username = (
        getattr(resolved_settings, "telegram_bot_username", None)
        or os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
        or None
    )
    esc_secret = (
        getattr(resolved_settings, "telegram_webhook_secret", None)
        or os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
        or None
    )

    if esc_token:
        esc_storage = create_bot_fsm_storage(
            resolved_settings.redis_url,
            use_in_memory=not use_redis,
        )
        escalation_bot = TelegramEscalationBot(
            bot_token=esc_token,
            bot_username=esc_username,
            on_link_account=runtime.on_link_account,
            on_escalation_action=runtime.on_escalation_action,
            on_auto_reply_decision=runtime.on_auto_reply_decision,
            state_store=escalation_store,
            control_store=control_store,
            dispatcher=Dispatcher(storage=esc_storage),
        )
        runtime.escalation_bot = escalation_bot
        pipeline._escalation_bot = escalation_bot

        if esc_secret:
            try:
                runtime.escalation_handler = (
                    escalation_bot.create_escalation_webhook_handler(
                        secret_token=esc_secret,
                        dedup_store=telegram_dedup_store,
                        delete_webhook_on_shutdown=delete_on_shutdown,
                    )
                )
            except (TelegramBotConfigError, ValueError) as exc:
                logger.warning(
                    "Telegram escalation webhook disabled due to configuration: %s",
                    exc,
                )
        else:
            logger.warning(
                "TELEGRAM_WEBHOOK_SECRET is not configured; escalation webhook disabled."
            )
    else:
        logger.warning(
            "TELEGRAM_BOT_TOKEN is not configured; escalation webhook disabled."
        )

    biz_secret = (
        getattr(resolved_settings, "telegram_business_webhook_secret", None)
        or os.getenv("TELEGRAM_BUSINESS_WEBHOOK_SECRET", "").strip()
        or None
    )
    if biz_token:
        business_adapter = TelegramBusinessBotAdapter(
            bot_token=biz_token,
            on_incoming=runtime.ingest_meta_event,
            on_link_account=runtime._on_business_link_account,
            connection_store=business_connection_store,
            resolve_owner_workspace=business_connection_store.resolve_owner_workspace,
            escalation_bot_username=esc_username,
        )
        runtime.business_adapter = business_adapter

        if biz_secret:
            try:
                runtime.business_handler = (
                    business_adapter.create_business_webhook_handler(
                        secret_token=biz_secret,
                        dedup_store=telegram_dedup_store,
                        delete_webhook_on_shutdown=delete_on_shutdown,
                    )
                )
            except (TelegramBotConfigError, ValueError) as exc:
                logger.warning(
                    "Telegram business webhook disabled due to configuration: %s",
                    exc,
                )
        else:
            logger.warning(
                "TELEGRAM_BUSINESS_WEBHOOK_SECRET is not configured; business webhook disabled."
            )
    else:
        logger.warning(
            "TELEGRAM_BUSINESS_BOT_TOKEN is not configured; business webhook disabled."
        )

    return runtime
