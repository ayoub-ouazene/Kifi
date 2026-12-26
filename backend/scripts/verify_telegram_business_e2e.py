"""Live E2E verification script for Kifi Auto-Reply Bot (Secretary Mode).

Strictly uses ``TELEGRAM_BUSINESS_BOT_TOKEN`` via ``aiogram`` v3 — ZERO Telethon.
Supports three safe modes:

1. ``--inspect-updates``: calls ``get_me()`` and peeks pending updates without
   consuming offsets or sending any replies.
2. ``--listen-and-reply``: long-polls with explicit ``BUSINESS_ALLOWED_UPDATES``,
   ignores owner echoes and non-private chats, generates a tagged mock reply
   (or calls ``RAGWebSocketBridge`` with ``--use-bridge``), and prompts ``[y/N]``
   unless ``--auto-send`` (or ``--dry-run``) is supplied.
3. ``--send-reply --connection-id <ID> --chat-id <CHAT_ID> --text "<MSG>"``:
   sends a single reply directly through ``business_connection_id``.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable
from typing import Any

from aiogram import Bot, Dispatcher, Router
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramConflictError,
)
from aiogram.types import BusinessConnection, Message, Update

from live_adapters.config import settings
from live_adapters.exceptions import (
    LiveAdapterError,
    MessagingWindowExpiredError,
    PlatformDeliveryError,
)
from live_adapters.interfaces import InMemoryBusinessConnectionStore
from live_adapters.schemas import BusinessConnectionRecord
from live_adapters.telegram_business import (
    BUSINESS_ALLOWED_UPDATES,
    TelegramBusinessSender,
    _extract_can_reply,
    _extract_rights_dict,
    _find_sensitive_rights,
    _format_contact_name,
)

logger = logging.getLogger("verify_telegram_business_e2e")


def format_mock_reply(incoming_text: str, contact_name: str) -> str:
    """Build a clearly tagged Darija/Arabizi test reply for E2E verification."""
    preview = incoming_text.strip().replace("\n", " ")[:60]
    return (
        f"[Kifi E2E Test] Salam {contact_name}, wslni message ta3ek: "
        f'"{preview}". Kifi Auto-Reply khdam mzyan!'
    )


def should_process_business_message(
    message: Any, conn: BusinessConnectionRecord | None
) -> tuple[bool, str]:
    """Return ``(allowed, reason)`` enforcing private 1:1, enabled, and no-echo rules."""
    conn_id = getattr(message, "business_connection_id", None)
    if not conn_id:
        return False, "missing_business_connection_id"
    if conn is None:
        return False, "unknown_connection"
    if not conn.is_enabled:
        return False, "connection_disabled"
    if not conn.can_reply:
        return False, "rights_can_reply_false"
    sender = getattr(message, "from_user", None)
    if sender is not None and sender.id == conn.owner_user_id:
        return False, "owner_echo"
    chat = getattr(message, "chat", None)
    if getattr(chat, "type", None) != "private":
        return False, "non_private_chat"
    text = (getattr(message, "text", None) or "").strip()
    if not text:
        return False, "non_text_or_empty"
    return True, "ok"


def summarize_update(update: Update) -> str:
    """Format one pending Telegram ``Update`` concisely for ``--inspect-updates``."""
    if update.business_connection is not None:
        bc = update.business_connection
        can_reply = _extract_can_reply(bc)
        rights = _extract_rights_dict(bc)
        extra = _find_sensitive_rights(rights)
        warn = f" EXTRA_RIGHTS={extra}" if extra else ""
        return (
            f"[CONN] update_id={update.update_id} "
            f"business_connection_id={bc.id} owner_user_id={bc.user.id} "
            f"is_enabled={bc.is_enabled} rights.can_reply={can_reply}{warn}"
        )
    if update.business_message is not None:
        bm = update.business_message
        name = _format_contact_name(bm)
        preview = (bm.text or "<non-text>").replace("\n", " ")[:80]
        return (
            f"[INBOUND] update_id={update.update_id} "
            f"business_connection_id={bm.business_connection_id} "
            f"chat_id={bm.chat.id} contact={name!r} "
            f"from_user_id={getattr(bm.from_user, 'id', None)} "
            f"text={preview!r}"
        )
    if update.edited_business_message is not None:
        em = update.edited_business_message
        return (
            f"[E2E] update_id={update.update_id} edited_business_message "
            f"conn={em.business_connection_id} chat_id={em.chat.id}"
        )
    if update.deleted_business_messages is not None:
        dm = update.deleted_business_messages
        return (
            f"[E2E] update_id={update.update_id} deleted_business_messages "
            f"conn={dm.business_connection_id} chat_id={dm.chat.id} "
            f"count={len(dm.message_ids)}"
        )
    if update.message is not None:
        msg = update.message
        preview = (msg.text or "<non-text>").replace("\n", " ")[:60]
        return (
            f"[E2E] update_id={update.update_id} direct_message "
            f"chat_id={msg.chat.id} text={preview!r}"
        )
    return f"[E2E] update_id={update.update_id} type=other"


def _require_token() -> str:
    token = (settings.telegram_business_bot_token or "").strip()
    if not token:
        raise PlatformDeliveryError(
            "TELEGRAM_BUSINESS_BOT_TOKEN is missing in backend/.env"
        )
    return token


async def _confirm_send(
    prompt_text: str, *, auto_send: bool, input_fn: Callable[[str], str] = input
) -> bool:
    if auto_send:
        return True
    answer = await asyncio.to_thread(input_fn, prompt_text)
    return answer.strip().lower() in {"y", "yes"}


async def _generate_bridge_reply(
    *,
    workspace_id: str,
    contact_id: str,
    contact_name: str,
    incoming_text: str,
) -> str:
    """Request a reply from the configured ``RAGWebSocketBridge`` server."""
    from rag_bridge import (
        DoneEvent,
        ErrorEvent,
        EscalateEvent,
        InferenceRequest,
        MessagePartEvent,
        RAGWebSocketBridge,
        TokenEvent,
    )

    bridge = RAGWebSocketBridge()
    await bridge.connect()
    try:
        req = InferenceRequest(
            user_id=workspace_id,
            persona_id="e2e-test-persona",
            contact_id=contact_id,
            mode="live_reply",
            conversation_history=[
                {
                    "sender": contact_name,
                    "text": incoming_text,
                    "timestamp": "2026-12-24T00:00:00+00:00",
                }
            ],
            metadata={"platform": "telegram", "source": "verify_telegram_business_e2e"},
        )
        parts: list[MessagePartEvent] = []
        tokens: list[str] = []
        async for ev in bridge.stream_inference(req, timeout=30.0):
            if isinstance(ev, TokenEvent):
                tokens.append(ev.chunk)
            elif isinstance(ev, MessagePartEvent):
                parts.append(ev)
            elif isinstance(ev, EscalateEvent):
                return f"[Kifi E2E Escalate] reason={ev.reason} confidence={ev.confidence:.2f}"
            elif isinstance(ev, ErrorEvent):
                return f"[Kifi E2E RAG Error] {ev.code}: {ev.message}"
            elif isinstance(ev, DoneEvent):
                parts.sort(key=lambda p: p.part_index)
                if parts:
                    return "\n".join(p.text.strip() for p in parts if p.text.strip())
                return "".join(tokens).strip() or "(empty RAG reply)"
    finally:
        await bridge.disconnect()
    return "(incomplete RAG stream)"


async def run_inspect_updates() -> None:
    """Call ``get_me()`` and inspect pending queued updates without consuming them."""
    bot = Bot(token=_require_token())
    try:
        me = await bot.get_me()
        print(
            f"[E2E] Connected bot id={me.id} username=@{me.username} name={me.first_name!r}",
            flush=True,
        )
        updates = await bot.get_updates(
            timeout=0,
            limit=100,
            allowed_updates=BUSINESS_ALLOWED_UPDATES,
        )
        print(
            f"[E2E] Pending queued updates={len(updates)} "
            "(offset NOT advanced; nothing consumed or sent).",
            flush=True,
        )
        for upd in updates:
            print(summarize_update(upd), flush=True)
    except TelegramConflictError as exc:
        print(
            "[ERROR] TelegramConflictError: another poller/webhook is active on "
            f"TELEGRAM_BUSINESS_BOT_TOKEN ({exc}). Stop the other instance first.",
            flush=True,
        )
    except TelegramAPIError as exc:
        print(f"[ERROR] Telegram API error during inspect: {exc}", flush=True)
    finally:
        await bot.session.close()


async def run_send_reply(
    *,
    connection_id: str,
    chat_id: int,
    text: str,
    auto_send: bool,
    dry_run: bool,
) -> None:
    """Send one reply directly through ``business_connection_id``."""
    print(
        f"[REPLY] target connection_id={connection_id} chat_id={chat_id} "
        f"text={text!r} dry_run={dry_run}",
        flush=True,
    )
    if dry_run:
        print("[E2E] --dry-run enabled; message NOT sent.", flush=True)
        return
    if not await _confirm_send("Send this reply? [y/N]: ", auto_send=auto_send):
        print("[E2E] Cancelled by user; nothing sent.", flush=True)
        return

    bot = Bot(token=_require_token())
    sender = TelegramBusinessSender(
        bot=bot, typing_delay_min_s=0.0, typing_delay_max_s=0.0
    )
    try:
        res = await sender.send_reply_parts(
            workspace_id="e2e-local",
            account_id=connection_id,
            contact_id=str(chat_id),
            parts=[text],
        )
        print(
            f"[REPLY] Sent OK! status={res.status} parts={res.parts_sent} "
            f"message_ids={res.sent_message_ids} business_connection_id={connection_id}",
            flush=True,
        )
    except MessagingWindowExpiredError as exc:
        print(f"[ERROR] 24-hour window expired or invalid peer: {exc}", flush=True)
    except (PlatformDeliveryError, LiveAdapterError, TelegramAPIError) as exc:
        print(f"[ERROR] Failed to send reply: {exc}", flush=True)
    finally:
        await bot.session.close()


async def run_listen_and_reply(
    *,
    auto_send: bool,
    dry_run: bool,
    use_bridge: bool,
) -> None:
    """Run live long polling on ``TELEGRAM_BUSINESS_BOT_TOKEN`` and reply safely."""
    bot = Bot(token=_require_token())
    store = InMemoryBusinessConnectionStore()
    dispatcher = Dispatcher()
    router = Router(name="verify_tg_business_e2e")
    sender = TelegramBusinessSender(
        bot=bot, typing_delay_min_s=0.0, typing_delay_max_s=0.0
    )

    async def on_business_connection(connection: BusinessConnection) -> None:
        can_reply = _extract_can_reply(connection)
        rights = _extract_rights_dict(connection)
        extra = _find_sensitive_rights(rights)
        record = BusinessConnectionRecord(
            business_connection_id=connection.id,
            workspace_id="e2e-local",
            owner_user_id=connection.user.id,
            user_chat_id=connection.user_chat_id,
            is_enabled=bool(connection.is_enabled),
            can_reply=can_reply,
            rights=rights,
        )
        await store.upsert_connection(record)
        print(
            f"[CONN] id={record.business_connection_id} owner_user_id={record.owner_user_id} "
            f"is_enabled={record.is_enabled} rights.can_reply={record.can_reply}",
            flush=True,
        )
        if extra:
            print(
                f"[CONN] WARNING: extra sensitive rights enabled (unused by Kifi): {extra}",
                flush=True,
            )

    async def on_business_message(message: Message) -> None:
        conn_id = getattr(message, "business_connection_id", None)
        conn = await store.get_connection(conn_id) if conn_id else None
        if conn is None and conn_id:
            print(
                f"[INBOUND] Saw message on conn={conn_id} before business_connection "
                "update arrived; waiting for connection metadata (or toggle Chat Automation).",
                flush=True,
            )
            return

        allowed, reason = should_process_business_message(message, conn)
        if not allowed:
            logger.info(
                "Skipping business_message id=%s (%s)", message.message_id, reason
            )
            return

        contact_name = _format_contact_name(message)
        incoming_text = (message.text or "").strip()
        assert conn is not None and conn_id is not None
        print(
            f"[INBOUND] conn={conn_id} chat_id={message.chat.id} "
            f"contact={contact_name!r} text={incoming_text!r}",
            flush=True,
        )

        if use_bridge:
            try:
                reply_text = await _generate_bridge_reply(
                    workspace_id=conn.workspace_id,
                    contact_id=str(message.chat.id),
                    contact_name=contact_name,
                    incoming_text=incoming_text,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[ERROR] RAG bridge call failed: {exc}", flush=True)
                return
        else:
            reply_text = format_mock_reply(incoming_text, contact_name)

        print(f"[REPLY] Proposed reply: {reply_text!r}", flush=True)
        if dry_run:
            print("[E2E] --dry-run enabled; reply NOT sent.", flush=True)
            return
        if not await _confirm_send("Send this reply? [y/N]: ", auto_send=auto_send):
            print("[E2E] Skipped reply.", flush=True)
            return

        try:
            res = await sender.send_reply_parts(
                workspace_id=conn.workspace_id,
                account_id=conn_id,
                contact_id=str(message.chat.id),
                parts=[reply_text],
            )
            print(
                f"[REPLY] Delivered! message_ids={res.sent_message_ids} "
                f"business_connection_id={conn_id}",
                flush=True,
            )
        except MessagingWindowExpiredError as exc:
            print(f"[ERROR] 24-hour window expired: {exc}", flush=True)
        except (PlatformDeliveryError, LiveAdapterError, TelegramAPIError) as exc:
            print(f"[ERROR] Delivery failed: {exc}", flush=True)

    router.business_connection.register(on_business_connection)
    router.business_message.register(on_business_message)
    dispatcher.include_router(router)

    try:
        me = await bot.get_me()
        print(
            f"[E2E] Polling Kifi Auto-Reply @{me.username} (allowed_updates={BUSINESS_ALLOWED_UPDATES}). "
            f"auto_send={auto_send} dry_run={dry_run} use_bridge={use_bridge}. Press Ctrl+C to stop.",
            flush=True,
        )
        print(
            "[E2E] NOTE: Polling requires NO active webhook. If a webhook is set, run "
            "'uv run python -m scripts.manage_telegram_webhooks --bot business delete' first, "
            "and re-run 'set' afterward.",
            flush=True,
        )
        await dispatcher.start_polling(bot, allowed_updates=BUSINESS_ALLOWED_UPDATES)
    except TelegramConflictError as exc:
        print(
            f"[ERROR] TelegramConflictError: another poller is running with this token ({exc}).",
            flush=True,
        )
    except TelegramAPIError as exc:
        print(f"[ERROR] Telegram API error during polling: {exc}", flush=True)
    finally:
        await bot.session.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Live E2E verifier for Kifi Auto-Reply (Telegram Secretary Mode, NO Telethon)."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--inspect-updates",
        action="store_true",
        help="Inspect pending queued updates without consuming or replying.",
    )
    group.add_argument(
        "--listen-and-reply",
        action="store_true",
        help="Long-poll business_connection and business_message updates and reply safely.",
    )
    group.add_argument(
        "--send-reply",
        action="store_true",
        help="Send a single test reply via --connection-id and --chat-id.",
    )
    parser.add_argument("--connection-id", help="Telegram business_connection_id.")
    parser.add_argument("--chat-id", type=int, help="Target contact Telegram chat_id.")
    parser.add_argument("--text", help="Message text for --send-reply.")
    parser.add_argument(
        "--auto-send",
        action="store_true",
        help="Skip interactive [y/N] confirmation prompt.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Log proposed replies without calling send_message.",
    )
    parser.add_argument(
        "--use-bridge",
        action="store_true",
        help="Use RAGWebSocketBridge instead of the built-in Darija mock reply.",
    )
    return parser


async def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for live Telegram Business Bot E2E testing."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)
    try:
        if args.inspect_updates:
            await run_inspect_updates()
            return 0
        if args.listen_and_reply:
            await run_listen_and_reply(
                auto_send=args.auto_send,
                dry_run=args.dry_run,
                use_bridge=args.use_bridge,
            )
            return 0
        if args.send_reply:
            if not args.connection_id or args.chat_id is None or not args.text:
                print(
                    "[ERROR] --send-reply requires --connection-id, --chat-id, and --text.",
                    flush=True,
                )
                return 2
            await run_send_reply(
                connection_id=args.connection_id,
                chat_id=args.chat_id,
                text=args.text,
                auto_send=args.auto_send,
                dry_run=args.dry_run,
            )
            return 0
    except PlatformDeliveryError as exc:
        print(f"[ERROR] {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\n[E2E] Stopped by user.", flush=True)
        sys.exit(0)
