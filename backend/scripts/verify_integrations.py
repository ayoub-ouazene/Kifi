"""Standalone interactive CLI script to verify Telegram and Reddit flows locally."""

import argparse
import asyncio
import json
from urllib.parse import parse_qs, urlparse

from auth.security import generate_state, verify_state
from integrations.reddit import (
    exchange_reddit_code,
    fetch_reddit_pms,
    get_reddit_auth_url,
    get_reddit_user_profile,
    refresh_reddit_token,
)
from integrations.telegram import (
    fetch_telegram_history,
    list_telegram_dialogs,
    send_telegram_code,
    verify_telegram_2fa,
    verify_telegram_code,
)


async def run_telegram_flow() -> None:
    """Interactively test Telegram OTP/2FA login, dialog listing, and history export."""
    phone = input("Enter Telegram phone number (e.g. +213550123456): ").strip()
    sent = await send_telegram_code(phone)
    print("Code sent. Temp session captured.")

    code = input("Enter the verification code sent to your Telegram app: ").strip()
    auth_result = await verify_telegram_code(
        phone_number=phone,
        code=code,
        phone_code_hash=sent["phone_code_hash"],
        temp_session=sent["temp_session"],
    )

    if auth_result["status"] == "2fa_required":
        password = input("2FA enabled. Enter your Telegram cloud password: ").strip()
        auth_result = await verify_telegram_2fa(
            password=password,
            temp_session=auth_result["temp_session"],
        )

    session_string = auth_result["session_string"]
    print("Authenticated user:", json.dumps(auth_result["user_info"], indent=2))

    dialogs = await list_telegram_dialogs(session_string, limit=20)
    print(f"\nFound {len(dialogs)} dialogs:")
    for dialog in dialogs:
        print(f"  - [{dialog['chat_id']}] {dialog['name']} (unread={dialog['unread_count']})")

    if dialogs:
        raw_chat_id = input("\nEnter chat_id to fetch history (blank for first): ").strip()
        chat_id = int(raw_chat_id) if raw_chat_id else dialogs[0]["chat_id"]
        messages = await fetch_telegram_history(session_string, chat_id=chat_id, limit=20)
        print(f"\nFetched {len(messages)} text messages:")
        print(json.dumps(messages[:5], indent=2, ensure_ascii=False))


async def run_reddit_flow() -> None:
    """Interactively test Reddit OAuth2 URL, token exchange/refresh, and PM export."""
    state = generate_state()
    auth_url = get_reddit_auth_url(state)
    print("Open this URL in your browser and authorize the app:\n")
    print(auth_url)

    callback = input("\nPaste the full callback URL (or just the `code` value): ").strip()
    if callback.startswith("http"):
        parsed = parse_qs(urlparse(callback).query)
        incoming_state = (parsed.get("state") or [None])[0]
        if not verify_state(state, incoming_state):
            raise ValueError("CSRF state mismatch on Reddit callback URL")
        code = (parsed.get("code") or [""])[0]
    else:
        code = callback

    tokens = await exchange_reddit_code(code)
    print("Tokens acquired. Scope:", tokens["scope"])

    profile = await get_reddit_user_profile(tokens["access_token"])
    print("Reddit profile:", json.dumps(profile, indent=2))

    pms = await fetch_reddit_pms(tokens["access_token"], max_pages=2)
    print(f"\nFetched {len(pms)} normalized PMs:")
    print(json.dumps(pms[:5], indent=2, ensure_ascii=False))

    if tokens.get("refresh_token"):
        refreshed = await refresh_reddit_token(tokens["refresh_token"])
        print("\nRefresh token check succeeded. New scope:", refreshed["scope"])


async def main() -> None:
    """Parse CLI arguments and run the chosen integration verification flow."""
    parser = argparse.ArgumentParser(description="Verify Kifi Telegram & Reddit integrations.")
    parser.add_argument(
        "provider",
        choices=["telegram", "reddit", "all"],
        help="Which integration flow to run interactively.",
    )
    args = parser.parse_args()

    if args.provider in ("telegram", "all"):
        await run_telegram_flow()
    if args.provider in ("reddit", "all"):
        await run_reddit_flow()


if __name__ == "__main__":
    asyncio.run(main())
