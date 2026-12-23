# Backend Engineer Integration Guide (Chouaib)

> Living reference for FastAPI routes, session/state orchestration, and error handling across `auth/`, `integrations/`, and `rag_bridge/`. Keep appending new route contracts here as sprints progress.

---

## 1. Google & Meta OAuth 2.0 (`backend/auth/`)

`backend/auth/` is a standalone, framework-agnostic OAuth 2.0 client package. It contains no FastAPI routes, database queries, or session/JWT logic.

### Required Routes

- `GET /auth/google/login`
- `GET /auth/google/callback`
- `GET /auth/meta/login`
- `GET /auth/meta/callback`

### Flow & Security Rules

1. Configure `GoogleOAuth` / `MetaOAuth` from environment variables (`GOOGLE_*`, `META_*`). Never expose client secrets or commit `.env`.
2. On `/login`:
   - Validate provider is `"google"` or `"meta"`.
   - Call `state = generate_state()`.
   - Store `state` in a short-lived, `httponly=True`, `secure=True`, `samesite="lax"` cookie (`max_age=600`) or server-side session.
   - Redirect to `client.get_login_url(state)`.
   - *(If PKCE is required later, persist the code verifier alongside `state` and extend the client interface.)*
3. On `/callback`:
   - Read `code`, `state`, and any provider error params; delete the state cookie immediately after one attempt.
   - Call `verify_state(saved_state, incoming_state)` before exchanging the code; reject mismatches.
   - Call `profile = await client.get_user_profile(code)` -> returns `OAuthUserProfile`.
   - Pass `OAuthUserProfile` to the DB account-linking upsert service to get the internal `user_id`.
   - Issue your JWT or application session cookie and redirect to an allow-listed frontend URL (never put provider access tokens or client secrets in redirect URLs or logs).

### Example Route Pseudocode

```python
from auth import GoogleOAuth, MetaOAuth, generate_state, verify_state
from auth.exceptions import InvalidStateError, OAuthError, TokenExchangeError


def get_client(provider: str):
    if provider == "google":
        return GoogleOAuth(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI)
    if provider == "meta":
        return MetaOAuth(META_APP_ID, META_APP_SECRET, META_REDIRECT_URI)
    raise ValueError("Unsupported OAuth provider")


async def login(provider: str, response):
    client = get_client(provider)
    state = generate_state()
    response.set_cookie(
        "oauth_state",
        state,
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return redirect(client.get_login_url(state))


async def callback(provider: str, code: str | None, state: str | None, request, response):
    saved_state = request.cookies.get("oauth_state")
    response.delete_cookie("oauth_state", path="/auth")

    if not verify_state(saved_state, state):
        raise InvalidStateError("OAuth state validation failed")
    if not code:
        raise OAuthError("Provider did not return an authorization code")

    try:
        profile = await get_client(provider).get_user_profile(code)
    except TokenExchangeError as exc:
        raise OAuthError("OAuth authentication failed") from exc

    user = await upsert_oauth_account(profile)
    app_token = issue_application_session(user.id)
    return redirect(f"https://app.example.com/auth/complete?token={app_token}")
```

---

## 2. Social Platform Ingestion Bridges (`backend/integrations/`)

`backend/integrations/` exposes async services for connecting Telegram (MTProto `StringSession`) and Reddit (OAuth2 + PMs).

### Storage & Pipeline Rules (Important)

- **Persistent credentials belong in PostgreSQL, NOT Redis:** Store encrypted Telegram `StringSession` and encrypted Reddit `access_token` / `refresh_token` in PostgreSQL (`social_connections` / `accounts` once migrated by the DB Engineer—replace `app/services/social_store.py`'s Redis storage). Use Redis **strictly** for short-lived OTP challenges (`tg:challenge:*`) and CSRF states (`reddit:state:*`).
- **Full message pipeline (ZIP, Telegram, Reddit):**
  1. Extract raw messages (`ingestion/zip_parser`, `fetch_telegram_history`, or `fetch_reddit_pms`).
  2. Pass **all** extracted messages through `clean_messages()` (`knowledge_pipeline/steps/clean.py`).
  3. Persist the **cleaned** messages into PostgreSQL **`data_warehouse`** (`acc_id`, `conversation_id`, `sender_name`, `is_from_user`, `message`, `sent_at`, `is_selected`).
  4. Serve cleaned conversations to the UI so the user selects which conversations to keep (`is_selected = True`).
  5. Push only the selected conversations from `data_warehouse` to the **RAG pipeline** (chunking -> Qdrant/Milvus).

### Exception -> HTTP Status Mapping

Never expose `temp_session`, `session_string`, `access_token`, `refresh_token`, or provider secrets in HTTP responses or logs.

| Exception | HTTP Status | Client Behavior |
|---|---|---|
| `TelegramAuthError` | `400` / `401` | Invalid phone, invalid/expired OTP, bad 2FA password, or expired session. |
| `TelegramRateLimitError` | `429` | Include `Retry-After: str(exc.retry_after)` header when present. |
| `TelegramIntegrationError` | `502` | Upstream Telegram RPC error; log server-side and return generic error. |
| `RedditTokenError` | `400` / `401` | Invalid/expired code or revoked refresh token; restart Reddit OAuth. |
| `RedditRateLimitError` | `429` | Reddit API rate limit reached; retry later. |
| `RedditAPIError` | `502` | Upstream Reddit API failure; log server-side and return generic error. |
| `IntegrationConfigError` | `500` | Missing server env vars; alert ops without leaking details. |

### A. Telegram MTProto Routes

1. **`POST /api/v1/integrations/telegram/send-code`** (authenticated)
   - Calls `sent = await send_telegram_code(phone_number)` -> `{"phone_code_hash", "temp_session", "delivery_type"?, "next_type"?, "timeout"?}`.
   - Store `{"phone_number", "phone_code_hash", "temp_session"}` **server-side** in Redis (`tg:challenge:{user_id}:{challenge_id}`, TTL `600`s).
   - Return `{"status": "code_sent", "challenge_id": challenge_id, "delivery_type": sent.get("delivery_type"), "next_type": sent.get("next_type"), "timeout": sent.get("timeout")}` (**never** return `temp_session` or `phone_code_hash` to the browser).
2. **`POST /api/v1/integrations/telegram/resend-code`** (optional, authenticated)
   - Load challenge from Redis and call `sent = await resend_telegram_code(phone_number, phone_code_hash, temp_session)`.
   - Update `phone_code_hash` and `temp_session` in Redis and return updated delivery metadata.
3. **`POST /api/v1/integrations/telegram/cancel-code`** (optional, authenticated)
   - Load challenge from Redis, call `await cancel_telegram_code(phone_number, phone_code_hash, temp_session)`, and delete the Redis key so cancelled logins don't leave stale OTP hashes on Telegram's servers.
4. **`POST /api/v1/integrations/telegram/verify-code`** (authenticated)
   - Load challenge from Redis and call `await verify_telegram_code(...)`.
   - If `result["status"] == "2fa_required"`: update `temp_session` in Redis and return `{"status": "2fa_required", "challenge_id": challenge_id}`.
   - If `result["status"] == "authenticated"`: delete Redis key, persist encrypted `result["session_string"]` + `result["user_info"]` via DB service, and return `{"status": "authenticated", "account": result["user_info"]}`.
5. **`POST /api/v1/integrations/telegram/verify-2fa`** (authenticated)
   - Load `temp_session` from Redis, call `await verify_telegram_2fa(password, temp_session)`, delete Redis key, persist encrypted `session_string` + `user_info`, and return `{"status": "authenticated", "account": result["user_info"]}`.
6. **`GET /api/v1/integrations/telegram/dialogs`** (authenticated)
   - Decrypt `session_string` from PostgreSQL, call `await list_telegram_dialogs(session_string, limit=100)`, and return the list for the Conversation Selector UI.
7. **`POST /api/v1/integrations/telegram/ingest`** (authenticated -> background worker)
   - Decrypt `session_string` from PostgreSQL, enqueue a worker calling `await fetch_telegram_history(session_string, chat_id, limit)` -> `clean_messages()` -> persist cleaned messages into PostgreSQL `data_warehouse` so the user can select conversations before RAG indexing.

#### Telegram UX, Consent & Anti-Spam Notes (Important for Frontend + Backend)

- **Warn the user before `send-code`:** Telegram's official `777000` service account sends a hardcoded security warning (`"Do not give this code to anyone... This code can be used to log in to your Telegram account"`) for *every* MTProto login. Display a clear consent notice before triggering OTP delivery explaining that this warning is expected when linking Kifi, and that the code arrives inside their **Telegram app (`SentCodeTypeApp`)**—not via SMS—while another session is active.
- **Recognizable device name:** `TelegramBridge` defaults to `device_model="Kifi Desktop"` so users see **Kifi Desktop** in **Telegram → Settings → Devices** and can terminate the session anytime.
- **Avoid OTP rate-limiting / silent suppression:** Do not repeatedly call `send_telegram_code` for the same phone number on retries; enforce cooldowns (`timeout` if provided) and call `cancel_telegram_code` when the user aborts.
- **Single-process handshake optimization:** In single-worker environments, `TelegramBridge.open_client()` can keep one MTProto socket open across the handshake; in multi-worker FastAPI deployments, use the stateless Redis `temp_session` flow above.

### B. Reddit OAuth2 Routes

1. **`GET /api/v1/integrations/reddit/login`** (authenticated)
   - Generate `state = generate_state()`, bind `reddit:state:{state} -> user_id` in Redis (`ex=600`), and redirect to `get_reddit_auth_url(state)`.
2. **`GET /api/v1/integrations/reddit/callback`**
   - Verify `state` via `verify_state`, call `tokens = await exchange_reddit_code(code)` and `profile = await get_reddit_user_profile(tokens["access_token"])`, persist encrypted tokens in PostgreSQL, and redirect to the frontend.
3. **`POST /api/v1/integrations/reddit/ingest`** (authenticated -> background worker)
   - Load Reddit connection from PostgreSQL; if `token_expires_at <= now() + 60s`, call `await refresh_reddit_token(refresh_token)` and update encrypted tokens in PostgreSQL.
   - Enqueue a worker calling `await fetch_reddit_pms(access_token, max_pages=10)` -> `clean_messages()` -> persist cleaned messages into PostgreSQL `data_warehouse` for user selection before RAG indexing.

---

## 3. RAG WebSocket Bridge (`backend/rag_bridge/`)

`RAGWebSocketBridge` maintains one persistent multiplexed WebSocket connection to the RAG server (`RAG_WS_URL`) using `Authorization: Bearer <RAG_WS_API_KEY>`, auto-reconnect with exponential backoff, and per-`request_id` queues.

### FastAPI Lifespan Setup

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI
from rag_bridge import RAGWebSocketBridge

rag_bridge = RAGWebSocketBridge()  # reads RAG_WS_URL & RAG_WS_API_KEY from backend/.env


@asynccontextmanager
async def lifespan(app: FastAPI):
    await rag_bridge.connect()
    app.state.rag_bridge = rag_bridge
    try:
        yield
    finally:
        await rag_bridge.disconnect()
```

### Usage 1: Playground WebSocket (Token Streaming to UI)

```python
from fastapi import WebSocket
from rag_bridge import InferenceRequest, RAGBridgeConnectionError, RAGBridgeTimeoutError


async def playground_ws(websocket: WebSocket, persona_id: str, user_id: str):
    await websocket.accept()
    bridge = websocket.app.state.rag_bridge
    payload = await websocket.receive_json()

    req = InferenceRequest(
        user_id=user_id,
        persona_id=persona_id,
        mode="playground",
        conversation_history=payload["conversation_history"],
        metadata={"platform": "playground"},
    )
    try:
        async for event in bridge.stream_inference(req, timeout=30.0):
            await websocket.send_json(event.model_dump())
    except RAGBridgeTimeoutError:
        await websocket.send_json({"type": "error", "code": "TIMEOUT", "message": "RAG timed out"})
    except RAGBridgeConnectionError:
        await websocket.send_json({"type": "error", "code": "UNAVAILABLE", "message": "RAG offline"})
```

### Usage 2: Developer REST API (`POST /api/v1/agents/{persona_id}/generate-reply`) — Already Implemented

Implemented in `backend/app/routers/agents.py`, `backend/app/schemas/agents.py`, and `backend/app/services/developer_inference.py` (and `RAGWebSocketBridge` is wired into `backend/app/main.py` lifespan + `get_rag_bridge` dependency):

- **Auth:** Accepts `X-API-Key` (SHA-256 matched against `Persona.api_key_hash`) or JWT `Bearer`/cookie (verifying `Persona.user_id`). Ready for Chouaib's `POST/GET /keys` management routes and Redis rate-limiting middleware.
- **Validation & Debouncing:** Accepts `message` (str) or `messages` (list of strings or `{sender, text, timestamp}` turns), debounces same-sender turns within 120s, and checks `persona.is_active`, `persona.status == ready`, and `persona.limit_balance`.
- **Execution & Bursts:** Streams via `RAGWebSocketBridge.stream_inference()`, preserves `MessagePartEvent` ordering or splits token streams into natural texting bubbles (`messages_to_send`), and returns `escalated=True` + `escalation_reason` + `confidence_score` on `EscalateEvent`.

### Bridge Exceptions -> HTTP Status Mapping

| Exception | When Raised | Recommended HTTP / WS Action |
|---|---|---|
| `RAGBridgeConfigError` | Missing `RAG_WS_API_KEY` or invalid `RAG_WS_URL` | Fail startup / HTTP `500` |
| `RAGBridgeConnectionError` | Handshake rejected or socket dropped mid-stream | HTTP `503` / notify WS client |
| `RAGBridgeTimeoutError` | Stream exceeded `timeout` seconds | HTTP `504` / emit timeout event |
| `RAGBridgeProtocolError` | Malformed frame received from RAG server | Log alert / HTTP `502` |

---

## 4. Bidirectional Telegram Escalation Bot (`backend/telegram_bot/`)

`TelegramEscalationBot` is a standalone `aiogram` v3 service decoupled from FastAPI and PostgreSQL via three async callbacks and an injectable `EscalationStateStore` (default `InMemoryEscalationStateStore`).

### Callback & Outbound Interface

| Direction | Signature | Purpose |
|---|---|---|
| Inbound (Account Link) | `on_link_account(req: AccountLinkRequest) -> bool` | Validates `/start <one_time_token>` from Redis (`tg:bot:link:<token>`) and persists `telegram_chat_id` + `telegram_username` |
| Outbound (Alert Card) | `await bot.send_escalation_alert(alert: EscalationAlert) -> int` | Formats HTML alert (safe escaping + ≤ 4096 UTF-16 units), attaches inline buttons, and saves `EscalationRecord` (`pending`) |
| Inbound (Resolution) | `on_escalation_action(result: EscalationActionResult) -> None` | Executes once per `escalation_id` (`"approve"`, `"edit"`, or `"take_over"`). Immediately strips original buttons (`reply_markup=None`). |
| Inbound (Post-Action AR) | `on_auto_reply_decision(decision: AutoReplyDecision) -> None` | Fired once after `Approve` or `Edit Reply` when user taps **Continue Auto-Reply** (`keep_auto_reply=True`) or **Stop Auto-Reply** (`keep_auto_reply=False`) |

### Compact `callback_data` Contract (Strictly ≤ 64 UTF-8 Bytes)

- Escalation card buttons: `esc:ok:<id>` (`approve`), `esc:ed:<id>` (`edit`), `esc:to:<id>` (`take_over`)
- Post-action follow-up buttons: `ar:on:<id>` (`keep_auto_reply=True`), `ar:off:<id>` (`keep_auto_reply=False`)
- Standard 36-char UUIDs produce **42–43 bytes**; `EscalationAlert.escalation_id` enforces `<= 57` UTF-8 bytes and disallows `:`.

### Startup / Polling Lifecycle & Production Wiring

```python
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from rag_bridge import EscalateEvent
from telegram_bot import (
    AccountLinkRequest,
    AutoReplyDecision,
    EscalationActionResult,
    EscalationAlert,
    InvalidLinkTokenError,
    TelegramEscalationBot,
)


async def handle_link_account(req: AccountLinkRequest) -> bool:
    key = f"tg:bot:link:{req.token}"
    cached = await state_store.get_json(key)
    if not cached:
        raise InvalidLinkTokenError("Linking token is invalid or expired.")
    await state_store.delete(key)
    async with AsyncSessionLocal() as session:
        user = await session.get(User, uuid.UUID(cached["user_id"]))
        if user is None:
            return False
        user.telegram_chat_id = req.telegram_chat_id
        user.telegram_username = req.telegram_username
        await session.commit()
    return True


async def handle_escalation_action(result: EscalationActionResult) -> None:
    async with AsyncSessionLocal() as session:
        esc = await session.get(Escalation, uuid.UUID(result.escalation_id))
        if esc is None or esc.status == "resolved":
            return  # Transactional guard for multi-worker safety
        if result.action == "approve":
            esc.status = "resolved"
            esc.resolved_action = "approved"
            await dispatch_outbound_reply(esc.platform, esc.contact_id, esc.suggested_draft)
        elif result.action == "edit":
            esc.status = "resolved"
            esc.resolved_action = "edited"
            esc.custom_reply_text = result.custom_reply_text
            await dispatch_outbound_reply(esc.platform, esc.contact_id, result.custom_reply_text)
        elif result.action == "take_over":
            esc.status = "resolved"
            esc.resolved_action = "taken_over"
            await set_contact_auto_reply(session, esc.workspace_id, esc.platform, esc.contact_id, "paused_manual")
        await session.commit()


async def handle_auto_reply_decision(decision: AutoReplyDecision) -> None:
    new_status = "active" if decision.keep_auto_reply else "paused_manual"
    async with AsyncSessionLocal() as session:
        await set_contact_auto_reply(
            session, decision.workspace_id, decision.platform, decision.contact_id, new_status
        )
        await session.commit()


escalation_bot = TelegramEscalationBot(
    on_link_account=handle_link_account,
    on_escalation_action=handle_escalation_action,
    on_auto_reply_decision=handle_auto_reply_decision,
    state_store=postgres_or_redis_escalation_store,   # Replace InMemoryEscalationStateStore in prod
    control_store=postgres_auto_reply_control_store,  # Replace InMemoryAutoReplyControlStore in prod
)
```

### Platform-Scoped Auto-Reply Control Commands (`AutoReplyControlStore`)

The bot supports non-destructive 3-level auto-reply controls scoped strictly by `(workspace_id, platform, contact_id)`:

- **Commands registered via `set_my_commands`:** `/status`, `/platforms`, `/contacts [platform]`, `/paused`, `/pause_all`, `/resume_all`, `/pause <platform>`, `/resume <platform>`, `/cancel`.
- **Protocol to implement (`backend/telegram_bot/auto_reply.py`):**
  - `resolve_workspace_by_chat_id(telegram_chat_id: int) -> str | None`
  - `get_overview(workspace_id: str) -> AutoReplyOverview`
  - `set_global_paused(workspace_id: str, paused: bool) -> None`
  - `set_platform_paused(workspace_id: str, platform: str, paused: bool) -> None`
  - `set_contact_status(key: ContactKey, status: Literal["active", "paused_manual"]) -> ContactRecord`
  - `can_auto_reply(key: ContactKey, now: datetime | None = None) -> EffectiveReplyDecision`
- **Mandatory pre-check before calling `RAGWebSocketBridge` on live incoming DMs:**

```python
from telegram_bot import ContactKey

decision = await control_store.can_auto_reply(
    ContactKey(
        workspace_id=str(owner.id),
        platform=platform,        # e.g. "instagram", "telegram", "messenger", "reddit", "whatsapp"
        contact_id=contact_id,    # platform-specific ID (never match by display_name!)
    )
)
if not decision.allowed:
    # Reason is one of: global_paused, platform_paused, contact_paused_manual, contact_paused_until
    return
```

- **Shared source of truth:** When `control_store` is injected, `Take Over`, `Stop Auto-Reply`, and `Continue Auto-Reply` automatically call `control_store.set_contact_status(...)` (`paused_manual` / `active`), so avoid duplicating that contact-status write inside `on_escalation_action` / `on_auto_reply_decision`.
- **64-byte `callback_data` & ownership safety:** Control buttons use opaque bounded LRU refs (`ctrl:ct:<ref>:<page>`, `ctrl:pt:<ref>:<0|1>`, etc.) scoped to `workspace_id`, so long Meta PSIDs never overflow 64 bytes and User A cannot toggle User B's contacts.

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.escalation_bot = escalation_bot
    polling_task = asyncio.create_task(escalation_bot.start_polling())
    try:
        yield
    finally:
        await escalation_bot.stop()
        polling_task.cancel()
```

> **Multi-worker note:** Telegram permits only one active `getUpdates` poller per `TELEGRAM_BOT_TOKEN`. Run `start_polling()` in a single dedicated worker process in production, and inject a PostgreSQL/Redis-backed `EscalationStateStore` so state survives restarts.

### Triggering Alerts from `RAGWebSocketBridge`

1. **Before calling `bridge.stream_inference()`:** Check the contact's auto-reply status (`active` vs. `paused_manual` / `paused_until`); skip AI inference when paused.
2. **When `EscalateEvent` arrives:** Insert a `pending` row in PostgreSQL `escalations`, then call:

```python
if isinstance(event, EscalateEvent):
    alert = EscalationAlert(
        escalation_id=str(escalation_row.id),
        workspace_id=str(persona.user_id),
        telegram_chat_id=owner.telegram_chat_id,
        platform=platform,
        contact_name=contact_name,
        contact_id=contact_id,
        incoming_messages=[m["text"] for m in conversation_history],
        reason=event.reason,
        confidence=event.confidence,
        suggested_draft=getattr(event, "suggested_draft", None),  # Hides Approve button when None
    )
    await request.app.state.escalation_bot.send_escalation_alert(alert)
```

### Bot Exceptions & Error Handling

| Exception | Cause | Recommended Action |
|---|---|---|
| `TelegramBotConfigError` | Missing or whitespace-only `TELEGRAM_BOT_TOKEN` | Fail startup / HTTP `500` |
| `TelegramDeliveryError` | Telegram API rejected `send_message` or non-benign `edit_message_text` | Log warning, keep `escalations` row `pending` for retry/dashboard view |
| `InvalidLinkTokenError` | `/start <token>` missing/expired in Redis | Caught internally by bot and displayed to user as a friendly retry message |

*(Benign `TelegramBadRequest: message is not modified` is suppressed inside the bot. Callback queries always call `answer()` promptly so Telegram's spinner never hangs.)*

---

## 5. Environment Variables Reference

| Variable | Module | Description |
|---|---|---|
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REDIRECT_URI` | `auth` | Google OAuth 2.0 credentials |
| `META_APP_ID` / `META_APP_SECRET` / `META_REDIRECT_URI` | `auth` | Meta OAuth 2.0 credentials |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` | `integrations` | Telegram MTProto API credentials |
| `TELEGRAM_BOT_TOKEN` | `telegram_bot` | Bot API token from `@BotFather` |
| `TELEGRAM_BOT_USERNAME` | `telegram_bot` | Public bot username (no `@`) for `t.me/<username>?start=<token>` deep links |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` / `REDDIT_REDIRECT_URI` | `integrations` | Reddit OAuth2 app credentials |
| `REDDIT_USER_AGENT` | `integrations` | Descriptive header (default `web:kifi-app:v1.0.0 (by /u/kifi_dev)`) |
| `RAG_WS_URL` | `rag_bridge` | RAG WebSocket URL (default `ws://localhost:8001/ws/inference`) |
| `RAG_WS_API_KEY` | `rag_bridge` | Shared bearer token for `/ws/inference` handshake |
