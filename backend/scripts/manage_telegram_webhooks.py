"""CLI helper to manage Telegram webhooks for Escalation & Auto-Reply bots.

Supports ``set``, ``status``, ``delete``, and ``generate-secret`` without ever
printing bot tokens or secret tokens.
"""

import argparse
import asyncio
import secrets
import sys
from typing import Literal

from live_adapters.config import settings as live_settings
from live_adapters.telegram_business import TelegramBusinessBotAdapter
from telegram_bot.bot import TelegramEscalationBot
from telegram_bot.config import settings as esc_settings
from telegram_bot.exceptions import TelegramBotConfigError
from telegram_bot.webhook import fetch_webhook_status

BotChoice = Literal["escalation", "business", "both"]


def _selected_bots(choice: BotChoice) -> list[Literal["escalation", "business"]]:
    if choice == "both":
        return ["escalation", "business"]
    return [choice]


async def _run_for_bot(
    bot_kind: Literal["escalation", "business"],
    action: str,
    *,
    drop_pending_updates: bool,
) -> None:
    if bot_kind == "escalation":
        if not esc_settings.bot_token:
            raise TelegramBotConfigError("TELEGRAM_BOT_TOKEN is missing in .env")
        adapter: TelegramEscalationBot | TelegramBusinessBotAdapter = (
            TelegramEscalationBot(bot_token=esc_settings.bot_token)
        )
    else:
        if not live_settings.telegram_business_bot_token:
            raise TelegramBotConfigError(
                "TELEGRAM_BUSINESS_BOT_TOKEN is missing in .env"
            )
        adapter = TelegramBusinessBotAdapter(
            bot_token=live_settings.telegram_business_bot_token
        )

    bot = adapter._get_or_create_bot()
    try:
        if action == "set":
            if isinstance(adapter, TelegramEscalationBot):
                res = await adapter.register_escalation_webhook(
                    drop_pending_updates=drop_pending_updates
                )
            else:
                res = await adapter.register_business_webhook(
                    drop_pending_updates=drop_pending_updates
                )
            print(
                f"[WEBHOOK] bot={bot_kind} action=set ok=True url={res['url']} "
                f"allowed_updates={res['allowed_updates']} "
                f"max_connections={res['max_connections']} "
                f"drop_pending_updates={res['drop_pending_updates']}",
                flush=True,
            )
        elif action == "status":
            info = await fetch_webhook_status(bot)
            print(
                f"[WEBHOOK] bot={bot_kind} url={info.url!r} "
                f"pending_update_count={info.pending_update_count} "
                f"last_error_date={info.last_error_date} "
                f"last_error_message={info.last_error_message!r} "
                f"max_connections={info.max_connections} "
                f"allowed_updates={info.allowed_updates}",
                flush=True,
            )
        elif action == "delete":
            if isinstance(adapter, TelegramEscalationBot):
                ok = await adapter.remove_escalation_webhook(
                    drop_pending_updates=drop_pending_updates
                )
            else:
                ok = await adapter.remove_business_webhook(
                    drop_pending_updates=drop_pending_updates
                )
            print(
                f"[WEBHOOK] bot={bot_kind} action=delete ok={ok} "
                f"drop_pending_updates={drop_pending_updates}",
                flush=True,
            )
    finally:
        session = getattr(bot, "session", None)
        if session is not None and not getattr(session, "closed", False):
            await session.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manage Telegram webhooks for Kifi Escalation and Auto-Reply bots."
    )
    parser.add_argument(
        "--bot",
        choices=("escalation", "business", "both"),
        default="both",
        help="Target bot (default: both). Ignored for generate-secret.",
    )
    parser.add_argument(
        "action",
        choices=("set", "status", "delete", "generate-secret"),
        help="Webhook operation to execute.",
    )
    parser.add_argument(
        "--drop-pending-updates",
        action="store_true",
        help="Explicitly drop queued updates on set/delete (defaults to false).",
    )
    return parser


async def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for managing Telegram bot webhooks."""
    args = _build_parser().parse_args(argv)
    if args.action == "generate-secret":
        print(
            "[WEBHOOK] Generated fresh URL-safe secrets (paste locally into backend/.env; "
            "do not commit or share):",
            flush=True,
        )
        print(f"TELEGRAM_WEBHOOK_SECRET={secrets.token_urlsafe(32)}", flush=True)
        print(
            f"TELEGRAM_BUSINESS_WEBHOOK_SECRET={secrets.token_urlsafe(32)}",
            flush=True,
        )
        return 0

    try:
        for bot_kind in _selected_bots(args.bot):
            await _run_for_bot(
                bot_kind,
                args.action,
                drop_pending_updates=bool(args.drop_pending_updates),
            )
    except TelegramBotConfigError as exc:
        print(f"[WEBHOOK] CONFIG_ERROR: {exc}", flush=True)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[WEBHOOK] ERROR: {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\n[WEBHOOK] Interrupted.", flush=True)
        sys.exit(0)
