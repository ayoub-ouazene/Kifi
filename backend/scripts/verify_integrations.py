"""Standalone interactive CLI script to verify Telegram MTProto flows locally."""

import argparse
import asyncio
import json
import os

from telethon import functions
from telethon.errors import SessionPasswordNeededError

from integrations.telegram import (
    TelegramBridge,
    _build_user_info,
    _resolve_credentials,
    fetch_telegram_history,
    list_telegram_dialogs,
)


def _describe_telegram_delivery(sent: dict) -> None:
    """Print clear instructions showing where Telegram sent the verification code."""
    delivery = sent.get("delivery_type") or "Unknown"
    next_type = sent.get("next_type")
    timeout = sent.get("timeout")
    print(f"Telegram delivery_type={delivery} next_type={next_type} timeout={timeout}")
    if delivery == "SentCodeTypeApp":
        print(
            "-> Check the official 'Telegram' service chat (ID 777000) INSIDE your "
            "Telegram app (no SMS is sent while another session is active)."
        )
    elif delivery == "SentCodeTypeSms":
        print("-> Check your phone SMS inbox.")
    elif delivery == "SentCodeTypeFirebaseSms":
        print(
            "-> Telegram requested Firebase SMS attestation (third-party clients often "
            "cannot receive SMS unless another Telegram session is active)."
        )
    elif delivery == "SentCodeTypeEmailCode":
        print("-> Check your Telegram recovery email inbox.")
    elif delivery == "SentCodeTypeSetUpEmailRequired":
        print(
            "-> Telegram requires setting up a login email in the official app first."
        )


async def run_telegram_flow(session_string: str | None = None) -> None:
    """Interactively test Telegram login (with persistent connection), dialogs, and history."""
    api_id, api_hash = _resolve_credentials()
    bridge = TelegramBridge(api_id, api_hash)

    resolved_session = session_string or os.getenv("TELEGRAM_SESSION_STRING") or ""
    if not resolved_session:
        phone = input("Enter Telegram phone number (e.g. +213550123456): ").strip()
        async with bridge.open_client() as client:
            sent_obj = await client.send_code_request(phone)
            sent_info = bridge._build_code_sent(sent_obj, client.session.save())
            _describe_telegram_delivery(sent_info)

            while True:
                code = input(
                    "Enter verification code ('r' to resend, 'q' to cancel): "
                ).strip()
                if code.lower() == "q":
                    await client(
                        functions.auth.CancelCodeRequest(
                            phone_number=phone,
                            phone_code_hash=sent_info["phone_code_hash"],
                        )
                    )
                    print("Cancelled pending Telegram verification code.")
                    return
                if code.lower() == "r":
                    sent_obj = await client(
                        functions.auth.ResendCodeRequest(
                            phone_number=phone,
                            phone_code_hash=sent_info["phone_code_hash"],
                        )
                    )
                    sent_info = bridge._build_code_sent(sent_obj, client.session.save())
                    _describe_telegram_delivery(sent_info)
                    continue
                break

            try:
                user = await client.sign_in(
                    phone=phone,
                    code=code,
                    phone_code_hash=sent_info["phone_code_hash"],
                )
            except SessionPasswordNeededError:
                password = input(
                    "2FA enabled. Enter your Telegram cloud password: "
                ).strip()
                user = await client.sign_in(password=password)

            if user is None:
                user = await client.get_me()
            resolved_session = client.session.save()
            print(
                "Authenticated user:", _build_user_info(user).model_dump_json(indent=2)
            )
            print(
                "\nSave this StringSession locally for future test runs "
                "(keep it secret!):\n"
                f"TELEGRAM_SESSION_STRING={resolved_session}\n"
            )

    dialogs = await list_telegram_dialogs(resolved_session, limit=20)
    print(f"\nFound {len(dialogs)} dialogs:")
    for dialog in dialogs:
        kind = (
            "user"
            if dialog["is_user"]
            else ("group" if dialog["is_group"] else "channel")
        )
        print(
            f"  - [{dialog['chat_id']}] ({kind}) {dialog['name']} "
            f"(unread={dialog['unread_count']})"
        )

    if dialogs:
        raw_chat_id = input(
            "\nEnter chat_id to fetch history (blank for first): "
        ).strip()
        chat_id = int(raw_chat_id) if raw_chat_id else dialogs[0]["chat_id"]
        messages = await fetch_telegram_history(
            resolved_session, chat_id=chat_id, limit=20
        )
        print(f"\nFetched {len(messages)} text messages:")
        print(json.dumps(messages[:5], indent=2, ensure_ascii=False))


async def main() -> None:
    """Parse CLI arguments and run the Telegram verification flow."""
    parser = argparse.ArgumentParser(
        description="Verify Kifi Telegram MTProto integration."
    )
    parser.add_argument(
        "provider",
        choices=["telegram"],
        default="telegram",
        nargs="?",
        help="Integration flow to run interactively (telegram).",
    )
    parser.add_argument(
        "--session",
        default=None,
        help="Optional existing Telegram StringSession to skip OTP login.",
    )
    args = parser.parse_args()

    await run_telegram_flow(session_string=args.session)


if __name__ == "__main__":
    asyncio.run(main())
