"""Manual CLI script to test the Telegram Escalation Bot & Auto-Reply Controls live."""

import argparse
import asyncio
import logging
import uuid
from datetime import datetime

from telegram_bot import (
    AccountLinkRequest,
    AutoReplyControlStore,
    AutoReplyDecision,
    AutoReplyOverview,
    ContactKey,
    ContactRecord,
    ContactToggleStatus,
    EffectiveReplyDecision,
    EscalationActionResult,
    EscalationAlert,
    InMemoryAutoReplyControlStore,
    TelegramEscalationBot,
    build_demo_auto_reply_store,
)

DEMO_WORKSPACE_ID = "ws-local-test"


class LoggingAutoReplyControlStore:
    """Testing-only wrapper printing before -> after state traces on every mutation."""

    def __init__(self, inner: InMemoryAutoReplyControlStore) -> None:
        """Wrap an :class:`InMemoryAutoReplyControlStore` with clear terminal traces."""
        self._inner = inner

    def link_chat(self, telegram_chat_id: int, workspace_id: str) -> None:
        """Delegate chat linking to the wrapped store and print confirmation."""
        self._inner.link_chat(telegram_chat_id, workspace_id)
        print(
            f"[STORE] link_chat chat_id={telegram_chat_id} -> workspace={workspace_id}",
            flush=True,
        )

    async def resolve_workspace_by_chat_id(self, telegram_chat_id: int) -> str | None:
        """Delegate workspace lookup to the wrapped store."""
        return await self._inner.resolve_workspace_by_chat_id(telegram_chat_id)

    async def get_overview(self, workspace_id: str) -> AutoReplyOverview:
        """Delegate overview read to the wrapped store."""
        return await self._inner.get_overview(workspace_id)

    async def set_global_paused(self, workspace_id: str, paused: bool) -> None:
        """Log before -> after global pause transition and delegate."""
        before = (await self._inner.get_overview(workspace_id)).global_paused
        await self._inner.set_global_paused(workspace_id, paused)
        print(
            f"[STORE] set_global_paused workspace={workspace_id}: {before} -> {paused}",
            flush=True,
        )

    async def set_platform_paused(
        self, workspace_id: str, platform: str, paused: bool
    ) -> None:
        """Log before -> after platform pause transition and delegate."""
        norm = platform.strip().lower()
        before_ov = await self._inner.get_overview(workspace_id)
        before = before_ov.platform_paused.get(norm, False)
        await self._inner.set_platform_paused(workspace_id, norm, paused)
        print(
            f"[STORE] set_platform_paused workspace={workspace_id} "
            f"platform={norm}: {before} -> {paused}",
            flush=True,
        )

    async def set_contact_status(
        self, key: ContactKey, status: ContactToggleStatus
    ) -> ContactRecord:
        """Log before -> after contact mutation, effective decision, and siblings."""
        before_ov = await self._inner.get_overview(key.workspace_id)
        prev = next(
            (c for c in before_ov.contacts if c.key.as_tuple() == key.as_tuple()),
            None,
        )
        before_status = prev.status if prev is not None else "active"
        updated = await self._inner.set_contact_status(key, status)
        decision = await self._inner.can_auto_reply(key)
        print(
            f"[STORE] set_contact_status ({key.workspace_id}, {key.platform}, "
            f"{key.contact_id}): {before_status} -> {updated.status} "
            f"| effective_can_reply={decision.allowed} (reason={decision.reason})",
            flush=True,
        )
        # Print sibling check when another platform has the same display_name (e.g., Ahmed).
        for other in before_ov.contacts:
            if (
                other.display_name.lower() == updated.display_name.lower()
                and other.platform != key.platform
            ):
                other_dec = await self._inner.can_auto_reply(other.key)
                print(
                    f"[CHECK] ({other.workspace_id}, {other.platform}, "
                    f"{other.contact_id}) untouched: "
                    f"effective_can_reply={other_dec.allowed} "
                    f"(reason={other_dec.reason})",
                    flush=True,
                )
        return updated

    async def can_auto_reply(
        self, key: ContactKey, now: datetime | None = None
    ) -> EffectiveReplyDecision:
        """Delegate effective status check to the wrapped store."""
        return await self._inner.can_auto_reply(key, now=now)


async def _run_poll(send_alert_chat_id: int | None) -> None:
    """Seed demo multi-platform contacts, optionally send an alert, and poll."""
    raw_store = build_demo_auto_reply_store(DEMO_WORKSPACE_ID)
    control_store: AutoReplyControlStore = LoggingAutoReplyControlStore(raw_store)
    assert isinstance(control_store, LoggingAutoReplyControlStore)
    if send_alert_chat_id is not None:
        control_store.link_chat(send_alert_chat_id, DEMO_WORKSPACE_ID)

    async def _log_link(req: AccountLinkRequest) -> bool:
        control_store.link_chat(req.telegram_chat_id, DEMO_WORKSPACE_ID)
        print(
            f"\n[LINK] Linked chat_id={req.telegram_chat_id} "
            f"(username={req.telegram_username!r}) to workspace={DEMO_WORKSPACE_ID!r} "
            f"via token={req.token!r}",
            flush=True,
        )
        return True

    async def _log_action(result: EscalationActionResult) -> None:
        print(
            f"\n[ACTION] escalation_id={result.escalation_id} action={result.action!r} "
            f"chat_id={result.acted_by_chat_id} custom_reply={result.custom_reply_text!r}",
            flush=True,
        )

    async def _log_auto_reply_decision(decision: AutoReplyDecision) -> None:
        print(
            f"\n[AUTO_REPLY] escalation_id={decision.escalation_id} "
            f"workspace_id={decision.workspace_id} platform={decision.platform!r} "
            f"contact_id={decision.contact_id!r} keep_auto_reply={decision.keep_auto_reply} "
            f"chat_id={decision.acted_by_chat_id}",
            flush=True,
        )

    bot = TelegramEscalationBot(
        on_link_account=_log_link,
        on_escalation_action=_log_action,
        on_auto_reply_decision=_log_auto_reply_decision,
        control_store=control_store,
    )
    try:
        if send_alert_chat_id is not None:
            alert = EscalationAlert(
                escalation_id=str(uuid.uuid4()),
                workspace_id=DEMO_WORKSPACE_ID,
                telegram_chat_id=send_alert_chat_id,
                platform="telegram",
                contact_name="Ahmed",
                contact_id="tg_1001001",
                incoming_messages=[
                    "Salam khoya, te9der tba3atli CCP ta3ek doka?",
                    "Rani zerban chweya",
                ],
                reason="Financial inquiry detected (below confidence threshold)",
                confidence=0.41,
                suggested_draft="Salam khoya, nchouf m3ak lyoum f l3chiya nchlh.",
            )
            msg_id = await bot.send_escalation_alert(alert)
            print(
                f"[ALERT] Sent sample escalation alert (message_id={msg_id}) "
                f"to chat_id={send_alert_chat_id}",
                flush=True,
            )
        print(
            "[BOT] Running with InMemoryAutoReplyControlStore "
            "(no HTTP/PostgreSQL attached yet).\n"
            "[BOT] Seeded demo contacts include 'Ahmed' on BOTH Telegram and Instagram.\n"
            "[BOT] First time? Send /start test123 to link your chat_id.\n"
            "[BOT] Try: /status, /platforms, /contacts, /pause_all, /resume_all, /paused.\n"
            "[BOT] Press Ctrl+C to stop.",
            flush=True,
        )
        await bot.start_polling()
    finally:
        await bot.stop()


async def main() -> None:
    """Configure INFO logging, parse CLI args, and run live polling."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Verify the Kifi Telegram Escalation Bot and Auto-Reply Controls."
    )
    parser.add_argument(
        "--send-alert",
        type=int,
        default=None,
        metavar="CHAT_ID",
        help="Link CHAT_ID and send a sample escalation alert before polling.",
    )
    args = parser.parse_args()
    await _run_poll(args.send_alert)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
