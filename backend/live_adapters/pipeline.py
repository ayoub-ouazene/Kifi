"""Decoupled end-to-end orchestrator wiring live adapters, controls, RAG, and bot."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from rag_bridge import (
    DoneEvent,
    ErrorEvent,
    EscalateEvent,
    InferenceRequest,
    MessagePartEvent,
    RAGBridgeError,
    TokenEvent,
)
from telegram_bot.auto_reply import AutoReplyControlStore, ContactKey
from telegram_bot.schemas import EscalationActionResult, EscalationAlert

from .exceptions import (
    LiveAdapterError,
    MessagingWindowExpiredError,
    PlatformDeliveryError,
    RateLimitedError,
)
from .interfaces import (
    AccountResolver,
    BurstDebouncer,
    ConversationHistoryProvider,
    DeduplicationStore,
    OutboundSenderRegistry,
    TelegramChatIdProvider,
)
from .schemas import EscalationContext, IncomingMessageEvent, OutgoingReplyResult

logger = logging.getLogger(__name__)

EscalationCreatedCallback = Callable[[EscalationContext], Awaitable[None]]


def merge_burst_turns(burst: list[IncomingMessageEvent]) -> list[dict[str, Any]]:
    """Convert a debounced same-contact burst into one ``InferenceRequest`` turn.

    Preserves chronological message ordering and joins rapid consecutive texts
    with newlines using the earliest/latest turn timestamp.
    """
    if not burst:
        return []
    ordered = sorted(burst, key=lambda e: e.timestamp)
    merged_text = "\n".join(ev.text.strip() for ev in ordered if ev.text.strip())
    if not merged_text:
        return []
    return [
        {
            "sender": ordered[-1].contact_name,
            "text": merged_text,
            "timestamp": ordered[-1].timestamp.isoformat(),
        }
    ]


class LiveMessagePipeline:
    """Orchestrates incoming live DMs through dedup, 3-level gating, RAG, and egress.

    Stays strictly decoupled from FastAPI and PostgreSQL by taking injectable
    Protocols for account lookup, deduplication, history, debouncing, outbound
    delivery, RAG streaming, and Telegram escalation alerts.
    """

    def __init__(
        self,
        *,
        account_resolver: AccountResolver,
        dedup_store: DeduplicationStore,
        control_store: AutoReplyControlStore,
        history_provider: ConversationHistoryProvider,
        debouncer: BurstDebouncer,
        sender_registry: OutboundSenderRegistry,
        rag_bridge: Any,
        escalation_bot: Any | None = None,
        telegram_chat_id_provider: TelegramChatIdProvider | None = None,
        on_escalation_created: EscalationCreatedCallback | None = None,
        telegram_listener: Any | None = None,
        inference_timeout: float = 30.0,
    ) -> None:
        """Initialize the pipeline with all decoupled collaborator services."""
        self._account_resolver = account_resolver
        self._dedup_store = dedup_store
        self._control_store = control_store
        self._history_provider = history_provider
        self._debouncer = debouncer
        self._sender_registry = sender_registry
        self._rag_bridge = rag_bridge
        self._escalation_bot = escalation_bot
        self._telegram_chat_id_provider = telegram_chat_id_provider
        self._on_escalation_created = on_escalation_created
        self._telegram_listener = telegram_listener
        self._inference_timeout = inference_timeout
        self._locks: dict[tuple[str, str, str], asyncio.Lock] = {}

    def _get_lock(self, key: ContactKey) -> asyncio.Lock:
        tuple_key = key.as_tuple()
        lock = self._locks.get(tuple_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[tuple_key] = lock
        return lock

    async def handle_incoming(self, event: IncomingMessageEvent) -> bool:
        """Ingest one normalized DM, applying dedup and pre-debounce gating.

        Returns:
            ``True`` if accepted into the debouncer; ``False`` if dropped as a
            duplicate or blocked by global/platform/contact auto-reply settings.
        """
        is_new = await self._dedup_store.mark_seen_if_new(
            event.platform, event.account_id, event.message_id
        )
        if not is_new:
            logger.info(
                "Duplicate message dropped (%s, %s, %s)",
                event.platform,
                event.account_id,
                event.message_id,
            )
            return False

        contact_key = ContactKey(
            workspace_id=event.workspace_id,
            platform=event.platform,
            contact_id=event.contact_id,
        )
        decision = await self._control_store.can_auto_reply(contact_key)
        if not decision.allowed:
            logger.info(
                "Pre-debounce gate blocked (%s, %s, %s): reason=%s",
                event.workspace_id,
                event.platform,
                event.contact_id,
                decision.reason,
            )
            return False

        await self._debouncer.submit(event, self._process_burst)
        return True

    async def _process_burst(
        self, burst: list[IncomingMessageEvent]
    ) -> OutgoingReplyResult | None:
        """Process one flushed same-contact burst under a per-contact lock."""
        if not burst:
            return None

        last = burst[-1]
        contact_key = ContactKey(
            workspace_id=last.workspace_id,
            platform=last.platform,
            contact_id=last.contact_id,
        )

        lock = self._get_lock(contact_key)
        async with lock:
            # Post-debounce re-check catches Take Over / Pause tapped mid-debounce.
            decision = await self._control_store.can_auto_reply(contact_key)
            if not decision.allowed:
                logger.info(
                    "Post-debounce gate cancelled (%s, %s, %s): reason=%s",
                    last.workspace_id,
                    last.platform,
                    last.contact_id,
                    decision.reason,
                )
                return None

            resolved = await self._account_resolver.resolve_account(
                last.platform, last.account_id
            )
            if resolved is None:
                logger.warning(
                    "Account disappeared before flush (%s, %s); skipping burst",
                    last.platform,
                    last.account_id,
                )
                return None
            workspace_id, persona_id = resolved

            history = await self._history_provider.get_recent_history(
                contact_key, limit=20
            )
            burst_turns = merge_burst_turns(burst)
            if not burst_turns:
                return None

            req = InferenceRequest(
                user_id=workspace_id,
                persona_id=persona_id,
                contact_id=last.contact_id,
                mode="live_reply",
                conversation_history=[*history, *burst_turns],
                metadata={
                    "platform": last.platform,
                    "account_id": last.account_id,
                    "contact_name": last.contact_name,
                    "burst_size": len(burst),
                },
            )

            parts: list[MessagePartEvent] = []
            token_chunks: list[str] = []

            try:
                async for ev in self._rag_bridge.stream_inference(
                    req, timeout=self._inference_timeout
                ):
                    if isinstance(ev, TokenEvent):
                        token_chunks.append(ev.chunk)
                    elif isinstance(ev, MessagePartEvent):
                        parts.append(ev)
                    elif isinstance(ev, EscalateEvent):
                        await self._route_escalation(
                            event=ev,
                            burst=burst,
                            workspace_id=workspace_id,
                        )
                        return None
                    elif isinstance(ev, ErrorEvent):
                        logger.error(
                            "RAG ErrorEvent on request_id=%s code=%s message=%s; failing closed",
                            ev.request_id,
                            ev.code,
                            ev.message,
                        )
                        return OutgoingReplyResult(
                            platform=last.platform,
                            account_id=last.account_id,
                            contact_id=last.contact_id,
                            status="failed",
                            error=f"{ev.code}: {ev.message}",
                        )
                    elif isinstance(ev, DoneEvent):
                        parts.sort(key=lambda p: p.part_index)
                        bubbles = [p.text.strip() for p in parts if p.text.strip()]
                        if not bubbles:
                            assembled = "".join(token_chunks).strip()
                            if assembled:
                                bubbles = [assembled]
                        if not bubbles:
                            logger.warning(
                                "RAG DoneEvent produced empty reply for request_id=%s",
                                ev.request_id,
                            )
                            return None
                        return await self._deliver_safe(
                            platform=last.platform,
                            workspace_id=workspace_id,
                            account_id=last.account_id,
                            contact_id=last.contact_id,
                            parts=bubbles,
                        )
            except RAGBridgeError as exc:
                logger.error(
                    "RAG bridge error for (%s, %s, %s): %s; failing closed",
                    workspace_id,
                    last.platform,
                    last.contact_id,
                    exc,
                )
                return OutgoingReplyResult(
                    platform=last.platform,
                    account_id=last.account_id,
                    contact_id=last.contact_id,
                    status="failed",
                    error=str(exc),
                )

            logger.error(
                "RAG stream ended without terminal event for (%s, %s, %s); failing closed",
                workspace_id,
                last.platform,
                last.contact_id,
            )
            return OutgoingReplyResult(
                platform=last.platform,
                account_id=last.account_id,
                contact_id=last.contact_id,
                status="failed",
                error="Incomplete RAG stream",
            )

    async def _deliver_safe(
        self,
        *,
        platform: str,
        workspace_id: str,
        account_id: str,
        contact_id: str,
        parts: list[str],
    ) -> OutgoingReplyResult:
        """Dispatch bubbles via ``OutboundSenderRegistry`` with clean error mapping."""
        try:
            return await self._sender_registry.send_reply_parts(
                platform, workspace_id, account_id, contact_id, parts
            )
        except MessagingWindowExpiredError as exc:
            logger.warning("Messaging window expired: %s", exc)
            return OutgoingReplyResult(
                platform=platform,  # type: ignore[arg-type]
                account_id=account_id,
                contact_id=contact_id,
                status="window_expired",
                error=str(exc),
            )
        except (RateLimitedError, PlatformDeliveryError, LiveAdapterError) as exc:
            logger.error("Outbound delivery failed on %s: %s", platform, exc)
            return OutgoingReplyResult(
                platform=platform,  # type: ignore[arg-type]
                account_id=account_id,
                contact_id=contact_id,
                status="failed",
                error=str(exc),
            )

    async def _route_escalation(
        self,
        *,
        event: EscalateEvent,
        burst: list[IncomingMessageEvent],
        workspace_id: str,
    ) -> None:
        """Send an ``EscalationAlert`` to the owner's linked Telegram bot chat."""
        last = burst[-1]
        escalation_id = str(uuid.uuid4())
        suggested_draft = getattr(event, "suggested_draft", None)

        context = EscalationContext(
            escalation_id=escalation_id,
            workspace_id=workspace_id,
            platform=last.platform,
            account_id=last.account_id,
            contact_id=last.contact_id,
            suggested_draft=suggested_draft,
        )
        if self._on_escalation_created is not None:
            await self._on_escalation_created(context)

        if self._escalation_bot is None or self._telegram_chat_id_provider is None:
            logger.warning(
                "Escalation triggered (id=%s) but bot/chat_id provider is not configured",
                escalation_id,
            )
            return

        chat_id = await self._telegram_chat_id_provider.get_linked_chat_id(workspace_id)
        if chat_id is None:
            logger.warning(
                "Workspace %s has no linked Telegram chat_id for escalation %s",
                workspace_id,
                escalation_id,
            )
            return

        alert = EscalationAlert(
            escalation_id=escalation_id,
            workspace_id=workspace_id,
            telegram_chat_id=chat_id,
            platform=last.platform,
            contact_name=last.contact_name,
            contact_id=last.contact_id,
            incoming_messages=[ev.text for ev in burst if ev.text.strip()],
            reason=event.reason,
            confidence=event.confidence,
            suggested_draft=suggested_draft,
        )
        await self._escalation_bot.send_escalation_alert(alert)
        logger.info(
            "Routed escalation %s to Telegram chat_id=%s for (%s, %s)",
            escalation_id,
            chat_id,
            last.platform,
            last.contact_id,
        )

    async def handle_escalation_action(
        self,
        result: EscalationActionResult,
        context: EscalationContext,
    ) -> OutgoingReplyResult | None:
        """Deliver Telegram Bot ``Approve`` / ``Edit Reply`` back to the contact.

        Reuses the exact same :class:`OutboundSenderRegistry` as live auto-replies.
        """
        if result.action == "take_over":
            return None
        if result.action == "approve":
            text = (context.suggested_draft or "").strip()
        else:
            text = (result.custom_reply_text or "").strip()
        if not text:
            logger.warning(
                "No reply text available for escalation %s action=%s",
                result.escalation_id,
                result.action,
            )
            return None

        return await self._deliver_safe(
            platform=context.platform,
            workspace_id=context.workspace_id,
            account_id=context.account_id,
            contact_id=context.contact_id,
            parts=[text],
        )

    async def shutdown(self) -> None:
        """Cancel pending debounce timers and stop any attached Telegram listener."""
        await self._debouncer.shutdown()
        if self._telegram_listener is not None:
            await self._telegram_listener.stop_all()
