"""Standalone CLI script to verify Google and Meta OAuth2 login flows locally."""

import argparse
import asyncio
import html
import os
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from auth import GoogleOAuth, MetaOAuth, generate_state, verify_state
from auth.config import settings


def _resolve_google_client() -> GoogleOAuth:
    """Build a ``GoogleOAuth`` client from environment variables or config."""
    client_id = os.getenv("GOOGLE_CLIENT_ID") or settings.google_client_id
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET") or settings.google_client_secret
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI") or settings.google_redirect_uri
    if not client_id or not client_secret or not redirect_uri:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, and GOOGLE_REDIRECT_URI "
            "must be set in backend/.env"
        )
    return GoogleOAuth(
        client_id=client_id, client_secret=client_secret, redirect_uri=redirect_uri
    )


def _resolve_meta_client() -> MetaOAuth:
    """Build a ``MetaOAuth`` client from environment variables or config."""
    app_id = os.getenv("META_APP_ID") or settings.meta_app_id
    app_secret = os.getenv("META_APP_SECRET") or settings.meta_app_secret
    redirect_uri = os.getenv("META_REDIRECT_URI") or settings.meta_redirect_uri
    if not app_id or not app_secret or not redirect_uri:
        raise RuntimeError(
            "META_APP_ID, META_APP_SECRET, and META_REDIRECT_URI must be set in backend/.env"
        )
    return MetaOAuth(app_id=app_id, app_secret=app_secret, redirect_uri=redirect_uri)


def _capture_localhost_callback(
    redirect_uri: str, timeout: float = 180.0
) -> dict[str, list[str]]:
    """Run a temporary one-shot HTTP server to capture an OAuth callback locally.

    Args:
        redirect_uri: Registered localhost callback URL (e.g.,
            ``http://localhost:3000/auth/google/callback``).
        timeout: Maximum seconds to wait for the browser redirect.

    Returns:
        Parsed query-string parameters from the callback request.

    Raises:
        TimeoutError: If the browser callback does not arrive before ``timeout``.
    """
    parsed = urlparse(redirect_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    expected_path = parsed.path or "/"
    captured: dict[str, list[str]] = {}
    received = threading.Event()

    class _CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            req_url = urlparse(self.path)
            if req_url.path != expected_path:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not Found")
                return

            captured.update(parse_qs(req_url.query))
            error = (captured.get("error") or [None])[0]
            body = (
                f"OAuth error: {html.escape(error)}"
                if error
                else "OAuth callback received. You can close this tab and return to the terminal."
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<html><body><h3>{body}</h3></body></html>".encode())
            received.set()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer((host, port), _CallbackHandler)
    server.timeout = 0.5
    try:
        elapsed = 0.0
        while not received.is_set():
            server.handle_request()
            elapsed += 0.5
            if elapsed >= timeout:
                raise TimeoutError(
                    f"Timed out waiting for OAuth callback on {redirect_uri}"
                )
    finally:
        server.server_close()

    return captured


def _extract_code_and_verify_state(
    raw_input: str,
    expected_state: str,
) -> str:
    """Extract authorization code from pasted callback URL or raw code string.

    Args:
        raw_input: Full callback URL or bare authorization code.
        expected_state: CSRF state value sent in the authorization URL.

    Returns:
        Extracted authorization code.

    Raises:
        ValueError: If state validation fails or no code is present.
    """
    value = raw_input.strip()
    if value.startswith("http"):
        params = parse_qs(urlparse(value).query)
        error = (params.get("error") or [None])[0]
        if error:
            raise ValueError(f"Provider returned an error: {error}")
        incoming_state = (params.get("state") or [None])[0]
        if not verify_state(expected_state, incoming_state):
            raise ValueError("CSRF state mismatch on callback URL")
        code = (params.get("code") or [""])[0]
    else:
        code = value

    if not code:
        raise ValueError("No authorization code provided")
    return code


async def run_oauth_flow(
    provider: str,
    *,
    open_browser: bool = True,
    manual: bool = False,
) -> None:
    """Run an interactive browser-based OAuth2 verification flow for Google or Meta.

    Args:
        provider: Either ``"google"`` or ``"meta"``.
        open_browser: Whether to automatically open the login URL in the default browser.
        manual: If ``True``, skip the temporary local callback server and prompt to paste.
    """
    client = (
        _resolve_google_client() if provider == "google" else _resolve_meta_client()
    )
    state = generate_state()
    login_url = client.get_login_url(state)

    print(f"\n=== {provider.upper()} OAuth Login ===")
    print(f"Login URL:\n{login_url}\n")

    parsed_redirect = urlparse(client.redirect_uri)
    can_listen_locally = (
        not manual
        and parsed_redirect.scheme == "http"
        and parsed_redirect.hostname in {"localhost", "127.0.0.1"}
    )

    if can_listen_locally:
        try:
            if open_browser:
                print("Opening browser for login...")
                webbrowser.open(login_url)
            print(f"Waiting for callback on {client.redirect_uri} ...")
            params = await asyncio.to_thread(
                _capture_localhost_callback, client.redirect_uri
            )
            error = (params.get("error") or [None])[0]
            if error:
                raise ValueError(f"Provider returned an error: {error}")
            incoming_state = (params.get("state") or [None])[0]
            if not verify_state(state, incoming_state):
                raise ValueError("CSRF state mismatch on callback")
            code = (params.get("code") or [""])[0]
            if not code:
                raise ValueError("Callback did not include an authorization code")
        except OSError as exc:
            print(
                f"Could not bind local callback listener ({exc}); "
                "falling back to manual callback paste."
            )
            if open_browser:
                webbrowser.open(login_url)
            pasted = input("Paste the full callback URL (or just the `code` value): ")
            code = _extract_code_and_verify_state(pasted, state)
    else:
        if open_browser:
            print("Opening browser for login...")
            webbrowser.open(login_url)
        pasted = input("Paste the full callback URL (or just the `code` value): ")
        code = _extract_code_and_verify_state(pasted, state)

    profile = await client.get_user_profile(code)
    print(f"\n{provider.upper()} OAuth verified! Normalized profile:")
    print(profile.model_dump_json(indent=2))


async def main() -> None:
    """Parse CLI arguments and run Google and/or Meta OAuth verification."""
    parser = argparse.ArgumentParser(
        description="Test Google and Meta OAuth2 login flows with browser simulation."
    )
    parser.add_argument(
        "provider",
        choices=["google", "meta", "all"],
        help="Which OAuth provider to verify.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the login URL without opening a browser automatically.",
    )
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Skip local callback HTTP server and paste the callback URL manually.",
    )
    args = parser.parse_args()

    providers = ["google", "meta"] if args.provider == "all" else [args.provider]
    for provider in providers:
        await run_oauth_flow(
            provider,
            open_browser=not args.no_browser,
            manual=args.manual,
        )


if __name__ == "__main__":
    asyncio.run(main())
