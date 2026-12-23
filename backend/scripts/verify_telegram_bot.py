"""Manual CLI script to test the bidirectional Telegram Escalation Bot live."""

import argparse
import asyncio
import uuid

from telegram_bot import (
    AccountLinkRequest,
    AutoReplyDecision,
    EscalationActionResult,
    EscalationAlert,
    TelegramEscalationBot,
)


async def _log_link(req: AccountLinkRequest) -> bool:
    """Print account-linking payload received from ``/start <token>``."""
    print(
        f"\n[LINK] token={req.token!r} chat_id={req.telegram_chat_id} "
        f"username={req.telegram_username!r}"
    )
    return True


async def _log_action(result: EscalationActionResult) -> None:
    """Print escalation action received from inline button click or edit FSM."""
    print(
        f"\n[ACTION] escalation_id={result.escalation_id} action={result.action!r} "
        f"chat_id={result.acted_by_chat_id} custom_reply={result.custom_reply_text!r}"
    )


async def _log_auto_reply_decision(decision: AutoReplyDecision) -> None:
    """Print post-action Continue/Stop Auto-Reply decision."""
    print(
        f"\n[AUTO_REPLY] escalation_id={decision.escalation_id} "
        f"workspace_id={decision.workspace_id} platform={decision.platform!r} "
        f"contact_id={decision.contact_id!r} keep_auto_reply={decision.keep_auto_reply} "
        f"chat_id={decision.acted_by_chat_id}"
    )


async def _run_poll(send_alert_chat_id: int | None) -> None:
    """Start live polling and optionally send a sample escalation alert."""
    bot = TelegramEscalationBot(
        on_link_account=_log_link,
        on_escalation_action=_log_action,
        on_auto_reply_decision=_log_auto_reply_decision,
    )
    try:
        if send_alert_chat_id is not None:
            alert = EscalationAlert(
                escalation_id=str(uuid.uuid4()),
                workspace_id="ws-local-test",
                telegram_chat_id=send_alert_chat_id,
                platform="telegram",
                contact_name="Karim Test",
                contact_id="contact-test-1",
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
                f"to chat_id={send_alert_chat_id}"
            )
        print(
            "[BOT] Polling started. Try Approve, Edit Reply, Take Over, "
            "and Continue/Stop Auto-Reply on Telegram. Press Ctrl+C to stop."
        )
        await bot.start_polling()
    finally:
        await bot.stop()


async def main() -> None:
    """Parse CLI args and run live polling or send a sample alert."""
    parser = argparse.ArgumentParser(
        description="Verify the Kifi Telegram Escalation Bot interactively."
    )
    parser.add_argument(
        "--send-alert",
        type=int,
        default=None,
        metavar="CHAT_ID",
        help="Send a sample escalation alert to CHAT_ID before polling.",
    )
    args = parser.parse_args()
    await _run_poll(args.send_alert)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
