"""Standalone offline verification script for backend/live_adapters.

Simulates Telegram Business Bot, Facebook Messenger, and Instagram live DMs
end-to-end offline (zero Reddit).
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

from live_adapters import (
    EscalationContext,
    IncomingMessageEvent,
    InMemoryAccountResolver,
    InMemoryBusinessConnectionStore,
    InMemoryConversationHistoryProvider,
    InMemoryDeduplicationStore,
    InMemoryTelegramChatIdProvider,
    LiveMessagePipeline,
    OutboundSenderRegistry,
    OutgoingReplyResult,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
    list_onboarding_specs,
    parse_meta_webhook_payload,
    verify_webhook_signature,
)
from rag_bridge import DoneEvent, EscalateEvent, MessagePartEvent
from telegram_bot import (
    ContactKey,
    ContactRecord,
    EscalationActionResult,
    EscalationAlert,
    InMemoryAutoReplyControlStore,
)


class _MockRAGBridge:
    async def stream_inference(self, req, timeout: float = 30.0):
        last_text = req.conversation_history[-1]["text"]
        print(
            f"[BRIDGE] mode={req.mode} contact={req.contact_id} text={last_text!r}",
            flush=True,
        )
        if "ccp" in last_text.lower():
            yield EscalateEvent(
                request_id=req.request_id,
                reason="Financial inquiry detected",
                confidence=0.38,
            )
            return
        yield MessagePartEvent(
            request_id=req.request_id,
            text="Salam khoya, labas lhamdoullah!",
            part_index=0,
        )
        yield MessagePartEvent(
            request_id=req.request_id,
            text="Wach khassek?",
            part_index=1,
        )
        yield DoneEvent(request_id=req.request_id, tokens_used=42, confidence=0.94)


class _LoggingSender:
    def __init__(self, platform: str) -> None:
        self.platform = platform

    async def send_reply_parts(
        self, workspace_id: str, account_id: str, contact_id: str, parts: list[str]
    ) -> OutgoingReplyResult:
        print(
            f"[OUTBOUND] platform={self.platform} ws={workspace_id} "
            f"account={account_id} contact={contact_id} parts={parts}",
            flush=True,
        )
        return OutgoingReplyResult(
            platform=self.platform,  # type: ignore[arg-type]
            account_id=account_id,
            contact_id=contact_id,
            sent_message_ids=[f"{self.platform}-mock-{i}" for i in range(len(parts))],
            parts_sent=len(parts),
            status="sent",
        )


class _LoggingEscalationBot:
    async def send_escalation_alert(self, alert: EscalationAlert) -> int:
        print(
            f"[ESCALATE] chat_id={alert.telegram_chat_id} platform={alert.platform} "
            f"contact={alert.contact_name!r} confidence={alert.confidence} "
            f"reason={alert.reason!r} msgs={alert.incoming_messages}",
            flush=True,
        )
        return 9001


async def run_offline_simulation() -> None:
    """Simulate Telegram Business Bot + Messenger + Instagram end-to-end offline."""
    secret = "local-demo-webhook-secret"
    resolver = InMemoryAccountResolver()
    resolver.register_account(
        platform="instagram",
        account_id="ig-demo-1",
        workspace_id="ws-demo",
        persona_id="p-demo",
        meta_auth_mode="instagram_login",
    )
    resolver.register_account(
        platform="messenger",
        account_id="page-demo-1",
        workspace_id="ws-demo",
        persona_id="p-demo",
        meta_auth_mode="facebook_page",
    )
    resolver.register_account(
        platform="telegram",
        account_id="bc-demo-1",
        workspace_id="ws-demo",
        persona_id="p-demo",
    )

    control_store = InMemoryAutoReplyControlStore()
    control_store.seed_contact(
        ContactRecord(
            workspace_id="ws-demo",
            platform="instagram",
            contact_id="ahmed-ig",
            display_name="Ahmed",
            status="active",
        )
    )
    registry = OutboundSenderRegistry()
    registry.register("instagram", _LoggingSender("instagram"))
    registry.register("messenger", _LoggingSender("messenger"))
    registry.register("telegram", _LoggingSender("telegram"))

    chat_ids = InMemoryTelegramChatIdProvider()
    chat_ids.link("ws-demo", 123456789)
    dedup = InMemoryDeduplicationStore()
    debouncer = SlidingWindowDebouncer(debounce_seconds=0.3, max_burst_messages=10)
    pipeline = LiveMessagePipeline(
        account_resolver=resolver,
        dedup_store=dedup,
        control_store=control_store,
        history_provider=InMemoryConversationHistoryProvider(),
        debouncer=debouncer,
        sender_registry=registry,
        rag_bridge=_MockRAGBridge(),
        escalation_bot=_LoggingEscalationBot(),
        telegram_chat_id_provider=chat_ids,
    )

    biz_adapter = TelegramBusinessBotAdapter(
        bot_token="123:demo",
        on_incoming=pipeline.handle_incoming,
        connection_store=InMemoryBusinessConnectionStore(),
        resolve_owner_workspace=lambda _uid, _cid: asyncio.sleep(0, result="ws-demo"),
    )

    try:
        print(
            f"[ADAPTER] Loaded {len(list_onboarding_specs())} onboarding specs "
            "(telegram business_bot + mtproto, instagram, messenger).",
            flush=True,
        )

        # 1. Signed Instagram webhook burst + duplicate retry.
        for mid, text in [
            ("ig-1", "slm"),
            ("ig-1", "slm"),
            ("ig-2", "cv?"),
            ("ig-3", "win rak"),
        ]:
            body = json.dumps(
                {
                    "object": "instagram",
                    "entry": [
                        {
                            "messaging": [
                                {
                                    "sender": {"id": "ahmed-ig", "username": "Ahmed"},
                                    "recipient": {"id": "ig-demo-1"},
                                    "timestamp": int(
                                        datetime.now(UTC).timestamp() * 1000
                                    ),
                                    "message": {"mid": mid, "text": text},
                                }
                            ]
                        }
                    ],
                }
            ).encode("utf-8")
            sig = (
                "sha256="
                + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            )
            verify_webhook_signature(body, sig, secret)
            for ev in await parse_meta_webhook_payload(json.loads(body), resolver):
                accepted = await pipeline.handle_incoming(ev)
                tag = "[DEBOUNCE]" if accepted else "[DEDUP]"
                print(
                    f"{tag} platform={ev.platform} mid={ev.message_id} accepted={accepted}",
                    flush=True,
                )

        await asyncio.sleep(0.45)

        # 2. Signed Messenger webhook DM.
        fb_body = json.dumps(
            {
                "object": "page",
                "entry": [
                    {
                        "messaging": [
                            {
                                "sender": {"id": "karim-fb", "name": "Karim"},
                                "recipient": {"id": "page-demo-1"},
                                "timestamp": int(datetime.now(UTC).timestamp() * 1000),
                                "message": {"mid": "fb-1", "text": "Salam page!"},
                            }
                        ]
                    }
                ],
            }
        ).encode("utf-8")
        fb_sig = (
            "sha256="
            + hmac.new(secret.encode("utf-8"), fb_body, hashlib.sha256).hexdigest()
        )
        verify_webhook_signature(fb_body, fb_sig, secret)
        for ev in await parse_meta_webhook_payload(json.loads(fb_body), resolver):
            await pipeline.handle_incoming(ev)
        await asyncio.sleep(0.45)

        # 3. Telegram Business Bot connection + incoming DM triggering EscalateEvent.
        await biz_adapter.handle_business_connection(
            SimpleNamespace(
                id="bc-demo-1",
                user=SimpleNamespace(id=1001),
                user_chat_id=1001,
                is_enabled=True,
                can_reply=True,
                rights=None,
            )
        )
        print("[ADAPTER] Simulating Telegram Business Bot DM (escalation)", flush=True)
        await biz_adapter.handle_business_message(
            SimpleNamespace(
                business_connection_id="bc-demo-1",
                from_user=SimpleNamespace(
                    id=555, first_name="Ahmed", last_name="", username=None
                ),
                chat=SimpleNamespace(
                    id=555,
                    type="private",
                    first_name="Ahmed",
                    last_name="",
                    username=None,
                ),
                message_id=99,
                text="Bghit nse9sik 3la CCP ta3ek",
                date=datetime.now(UTC),
                reply_to_message=None,
            )
        )
        await asyncio.sleep(0.45)

        ctx = EscalationContext(
            escalation_id="esc-demo",
            workspace_id="ws-demo",
            platform="telegram",
            account_id="bc-demo-1",
            contact_id="555",
            suggested_draft="Salam khoya, nahdro f tilifoun ahsen.",
        )
        print(
            "[GATE] Simulating human Approve callback via OutboundSenderRegistry",
            flush=True,
        )
        await pipeline.handle_escalation_action(
            EscalationActionResult(
                escalation_id="esc-demo",
                action="approve",
                acted_by_chat_id=123456789,
            ),
            ctx,
        )

        # 4. Verify gate blocks paused contact.
        await control_store.set_contact_status(
            ContactKey(
                workspace_id="ws-demo", platform="instagram", contact_id="ahmed-ig"
            ),
            "paused_manual",
        )
        allowed = await pipeline.handle_incoming(
            IncomingMessageEvent(
                workspace_id="ws-demo",
                platform="instagram",
                account_id="ig-demo-1",
                contact_id="ahmed-ig",
                contact_name="Ahmed",
                message_id="ig-4",
                text="Still paused?",
                timestamp=datetime.now(UTC),
            )
        )
        print(
            f"[GATE] Paused IG contact accepted={allowed} (expected False)", flush=True
        )
    finally:
        await pipeline.shutdown()
        print("[ADAPTER] Pipeline shutdown cleanly.", flush=True)


async def main() -> None:
    """Configure logging and run offline simulation."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Verify backend/live_adapters end-to-end offline (TG Business Bot + IG + Messenger)."
    )
    parser.add_argument(
        "--telegram-dry-run",
        action="store_true",
        help="Verify TELEGRAM_API_ID / TELEGRAM_API_HASH config without connecting.",
    )
    args = parser.parse_args()
    if args.telegram_dry_run:
        from integrations.telegram import _resolve_credentials

        api_id, _api_hash = _resolve_credentials()
        print(
            f"[ADAPTER] Telegram MTProto credentials resolved (api_id={api_id}); dry-run OK."
        )
        return
    await run_offline_simulation()


if __name__ == "__main__":
    asyncio.run(main())
