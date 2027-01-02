# Backend Engineer Integration Guide (Chouaib)

> **⚠️ PERMANENT CHANGE — REDDIT REMOVED:** Reddit has been permanently dropped from Kifi (API requests closed, no inbox webhook support). Active platforms are strictly **`telegram`**, **`instagram`**, **`messenger`**, and **`whatsapp`**.
>
> **Backend/Frontend cleanup list (safe to remove together in one PR):**
> - `backend/app/routers/integrations.py` (55 matches: `/reddit/login`, `/reddit/callback`, `/reddit/ingest`, `_reddit_state_key`, Reddit exception handlers)
> - `backend/app/schemas/integrations.py` (lines 1, 95-96: `RedditIngestRequest`)
> - `backend/app/services/ingestion_bridge.py` (12 matches: `fetch_reddit_pms`, `reddit_pms_to_messages_documents`, `ingest_reddit_pms`)
> - `backend/app/services/social_store.py` (14 matches: `save_reddit_connection`, `load_reddit_connection`)
> - `backend/tests/conftest.py` (lines 44-50: `REDDIT_*` env fixtures) & `backend/tests/test_app_integrations.py` (47 matches)
> - Once removed, also delete `backend/integrations/reddit.py` and Reddit exports in `backend/integrations/{__init__,config,exceptions,schemas}.py` *(kept temporarily only so `app/` does not hit `ImportError` right now)*.
> - Frontend (Aymen): remove any Reddit Connect card, `/integrations/reddit/complete` route, and Reddit icons.

> Living reference for FastAPI routes, session/state orchestration, and error handling across `auth/`, `integrations/`, `telegram_bot/`, `live_adapters/`, and `rag_bridge/`. Keep appending new route contracts here as sprints progress.

---

## 1. Google OAuth 2.0 (`backend/auth/`)

`backend/auth/` is a standalone, framework-agnostic OAuth 2.0 client package for Google user sign-in (Meta user SSO was removed; the Meta app is used exclusively for Messenger, Instagram, and WhatsApp channels/webhooks). It contains no FastAPI routes, database queries, or session/JWT logic.

### Required Routes

- `GET /auth/google/login`
- `GET /auth/google/callback`

### Flow & Security Rules

1. Configure `GoogleOAuth` from environment variables (`GOOGLE_*`). Never expose client secrets or commit `.env`.
2. On `/login`:
   - Validate provider is `"google"`.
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
from auth import GoogleOAuth, generate_state, verify_state
from auth.exceptions import InvalidStateError, OAuthError, TokenExchangeError


def get_client(provider: str):
    if provider == "google":
        return GoogleOAuth(GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI)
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
        platform=platform,        # "telegram", "instagram", or "messenger"
        contact_id=contact_id,    # platform-specific ID (never match by display_name!)
    )
)
if not decision.allowed:
    # Reason is one of: global_paused, platform_paused, contact_paused_manual, contact_paused_until
    return
```

- **Shared source of truth:** When `control_store` is injected, `Take Over`, `Stop Auto-Reply`, and `Continue Auto-Reply` automatically call `control_store.set_contact_status(...)` (`paused_manual` / `active`), so avoid duplicating that contact-status write inside `on_escalation_action` / `on_auto_reply_decision`.
- **64-byte `callback_data` & ownership safety:** Control buttons use opaque bounded LRU refs (`ctrl:ct:<ref>:<page>`, `ctrl:pt:<ref>:<0|1>`, etc.) scoped to `workspace_id`, so long Meta PSIDs never overflow 64 bytes and User A cannot toggle User B's contacts.

### Telegram Webhook Routes (Production Default)

Production defaults to `TELEGRAM_TRANSPORT=webhook` via the shared `TelegramWebhookHandler` (`backend/telegram_bot/webhook.py`). Do **not** call `setWebhook` inside every container startup — register webhooks once at deploy time via `uv run python -m scripts.manage_telegram_webhooks --bot both set`, keep `TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN=false`, and close sessions via `await handler.close()` on shutdown.

```python
from fastapi import APIRouter, Header, HTTPException, Request, status
from telegram_bot import TelegramWebhookAuthError

tg_router = APIRouter(prefix="/webhooks/telegram", tags=["webhooks"])

# Created once during app lifespan:
# escalation_wh = escalation_bot.create_escalation_webhook_handler(dedup_store=pg_or_redis_tg_dedup)
# business_wh   = business_adapter.create_business_webhook_handler(dedup_store=pg_or_redis_tg_dedup)


@tg_router.post("/escalation")
async def telegram_escalation_webhook(
    request: Request,
    secret_token: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
) -> dict[str, str]:
    payload = await request.json()
    try:
        outcome = await request.app.state.escalation_wh.handle_raw_update(secret_token, payload)
    except TelegramWebhookAuthError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return {"status": outcome}


@tg_router.post("/business")
async def telegram_business_webhook(
    request: Request,
    secret_token: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
) -> dict[str, str]:
    payload = await request.json()
    try:
        outcome = await request.app.state.business_wh.handle_raw_update(secret_token, payload)
    except TelegramWebhookAuthError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return {"status": outcome}
```

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.escalation_bot = escalation_bot
    app.state.escalation_wh = escalation_bot.create_escalation_webhook_handler(dedup_store=tg_dedup)
    app.state.business_wh = business_adapter.create_business_webhook_handler(dedup_store=tg_dedup)
    try:
        yield
    finally:
        await app.state.live_pipeline.shutdown()
        await app.state.business_wh.close()      # Does NOT delete webhook when flag=false
        await app.state.escalation_wh.close()    # Does NOT delete webhook when flag=false
```

> **Background execution & state constraints:** Keep strong references to any `asyncio.create_task(...)` background tasks on persistent containers (or use a durable queue / `waitUntil` if running serverless). Swap `MemoryStorage`, `ControlCallbackRefs`, `InMemoryEscalationStateStore`, `InMemoryTelegramUpdateDedupStore`, and `SlidingWindowDebouncer` to PostgreSQL/Redis before running multiple replicas or serverless workers. Polling (`start_polling()`) is strictly for local CLI scripts.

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
| `TelegramBotConfigError` | Missing or invalid token / `secret_token` / HTTPS webhook URL | Fail startup / HTTP `500` |
| `TelegramWebhookAuthError` | Missing or mismatched `X-Telegram-Bot-Api-Secret-Token` | Return HTTP `403` |
| `TelegramDeliveryError` | Telegram API rejected `send_message` or non-benign `edit_message_text` | Log warning, keep `escalations` row `pending` for retry/dashboard view |
| `InvalidLinkTokenError` | `/start <token>` missing/expired in Redis | Caught internally by bot and displayed to user as a friendly retry message |

*(Benign `TelegramBadRequest: message is not modified` is suppressed inside the bot. Callback queries always call `answer()` promptly so Telegram's spinner never hangs.)*

---

## 5. Live Social Connectors & Orchestrator (`backend/live_adapters/`)

`backend/live_adapters/` connects incoming live DMs (**Telegram Auto-Reply Bot**, optional **Telegram MTProto**, **Instagram**, **Facebook Messenger**, and **WhatsApp Business**) to `AutoReplyControlStore`, `RAGWebSocketBridge`, `TelegramEscalationBot`, and a shared `OutboundSenderRegistry`. Reddit has been permanently removed.

### A. FastAPI Webhook Routes — 3 Dedicated Meta Endpoints

All three Meta products share `verify_webhook_signature` (exact `raw_body = await request.body()` **before** `json.loads`) and `verify_meta_webhook_challenge` (shared `META_WEBHOOK_VERIFY_TOKEN` or per-product overrides):

- **Messenger (`object == "page"`):** `GET` / `POST` `/webhooks/meta/messenger`
- **Instagram (`object == "instagram"`):** `GET` / `POST` `/webhooks/meta/instagram`
- **WhatsApp (`object == "whatsapp_business_account"`):** `GET` / `POST` `/webhooks/meta/whatsapp`

```python
import asyncio
import json

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from live_adapters import (
    MetaWebhookPlatform,
    WebhookSignatureError,
    WebhookVerificationError,
    parse_instagram_webhook_payload,
    parse_messenger_webhook_payload,
    parse_whatsapp_webhook_payload,
    verify_meta_webhook_challenge,
    verify_webhook_signature,
)

router = APIRouter(prefix="/webhooks/meta", tags=["webhooks"])

_PARSERS = {
    "messenger": parse_messenger_webhook_payload,
    "instagram": parse_instagram_webhook_payload,
    "whatsapp": parse_whatsapp_webhook_payload,
}


@router.get("/{platform}")
async def meta_webhook_verify(
    platform: MetaWebhookPlatform,
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> Response:
    try:
        echo = verify_meta_webhook_challenge(platform, mode, verify_token, challenge)
    except WebhookVerificationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return Response(content=echo, media_type="text/plain")


@router.post("/{platform}")
async def meta_webhook_ingest(
    platform: MetaWebhookPlatform, request: Request
) -> dict[str, str]:
    raw_body = await request.body()  # Exact raw bytes BEFORE json.loads!
    sig = request.headers.get("X-Hub-Signature-256")
    try:
        verify_webhook_signature(raw_body, sig, app_settings.meta_app_secret or "")
    except WebhookSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    payload = json.loads(raw_body)
    events = await _PARSERS[platform](payload, request.app.state.account_resolver)
    for event in events:
        asyncio.create_task(request.app.state.live_pipeline.handle_incoming(event))
    return {"status": "ok"}  # Return 200 OK in < 5s; heavy work runs async
```

> **Hosting & Verification Note:** Vercel handles the frontend and stateless webhook HTTP handlers (`GET`/`POST /webhooks/meta/*` returning `< 5s`), whereas long-running `RAGWebSocketBridge` / debouncer state works best on a persistent container or with hosted Redis. **Observed status (2027-01-02):** `GET /health` passes in production, and Messenger/Instagram-via-FB-Login/WhatsApp callbacks are saved in Meta's dashboard. Messenger's `messages` (`v27.0`) dashboard sample delivered to `/webhooks/meta/messenger` with a green success toast, **but this was only a synthetic field test with dummy IDs and `test_message` (no Page was authorized and no E2E reply ran).** No Instagram event was sent, no Page/IG account is authorized, and no WhatsApp number is registered. At last inspection, **Business Verification was incomplete** and **`Publish` was disabled (the reason `Publish` was disabled was not established)**, alongside a dashboard warning that production webhooks are only delivered after publication. Distinguishing restricted development-mode testing by eligible app-role users (subject to Meta's rules and asset/account authorization) from outside-user production access—where App Review, Advanced Access for relevant permissions, and provider verification may apply (exact statuses/applicability unverified; students not claimed categorically ineligible)—live delivery remains unverified for both modes on this app. **Decision:** For this student project, Meta business verification, publication, and other Meta production approvals are intentionally **not** being pursued now (recorded as Meta platform limitations for future decisions).

### A.1 Meta Channel OAuth, Data Deletion Callback & Dev Testing Guide

- **Do NOT reuse `/webhooks/meta/*` as a Meta OAuth Redirect URI:** `/webhooks/meta/{messenger,instagram,whatsapp}` only verify `hub.challenge` and process signed `POST` event payloads. `LiveAdaptersConfig` and `MetaChannelOAuthClient` reject any `META_CHANNEL_REDIRECT_URI` containing `/webhooks/meta/`.
- **Completed in `backend/live_adapters/` (Member 3 integration layer):**
  - `MetaChannelOAuthClient` (`live_adapters/meta_oauth.py`): builds authorization URLs (`get_authorize_url`), exchanges codes (`exchange_code`, preserving non-expiring SUAT tokens when `expires_in` is absent), discovers connected assets (`discover_messenger_pages`, `discover_instagram_assets`, `discover_whatsapp_assets`), inspects granted permissions (`inspect_granted_permissions`), and subscribes apps to webhooks (`subscribe_app` via `/{id}/subscribed_apps`).
  - `MetaAuthMode` (`schemas.py`, `meta.py`, `webhook_runtime.py`): supports `"instagram_login"` (`graph.instagram.com`), `"facebook_page"`, and `"unified_login"` (`graph.facebook.com`).
  - `MetaChannelConnectionStore` / `InMemoryMetaChannelConnectionStore`: persistence contract for `MetaChannelAsset` records.
  - Data Deletion Callback helpers (`live_adapters/meta.py`): `verify_and_parse_meta_signed_request(signed_request, META_APP_SECRET)` and `build_meta_data_deletion_response(user_id, status_url_base)`.
- **Remaining Teammate Scope (Untouched — Assigned to Chouaib / Mouatez):**
  - **Chouaib (M4 — FastAPI Routes):** Wire `GET /channels`, `/channels/meta/{platform}/login`, `/channels/meta/callback`, `DELETE /channels/{platform}/{account_id}` using `MetaChannelOAuthClient`, `POST /webhooks/meta/data-deletion` using `verify_and_parse_meta_signed_request` + `build_meta_data_deletion_response`, and `GET /api/v1/integrations/onboarding-specs` using `list_onboarding_specs()`.
  - **Mouatez (M5 — DB Models/Alembic):** Extend `SocialProvider` enum and `social_connections` in `db/models.py` for Meta channel tokens + `meta_auth_mode` (and clean up legacy `reddit` entries).
- **How Teammates Can Test Meta Locally / Dev-Mode Without Production Approvals:**
  1. **Synthetic Webhook Test:** Click **Test** on `messages` (`v27.0`) in Meta App Dashboard → Webhooks targeting `PUBLIC_BASE_URL/webhooks/meta/{messenger,instagram,whatsapp}` (verifies challenge, HMAC signature, and payload parser end-to-end).
  2. **Dev-Only Token Override Test (No OAuth DB Schema Needed Yet):** Seed an `Account` row (`acc_name` = Page ID, IG ID, or WhatsApp `phone_number_id`) and set `META_MESSENGER_ACCESS_TOKEN`, `META_INSTAGRAM_ACCESS_TOKEN`, or `WHATSAPP_TEST_PHONE_NUMBER_ID` + `WHATSAPP_TEST_ACCESS_TOKEN` in `.env` (`DbAccountResolver` reads these automatically). Note that pre-publication live delivery is subject to Meta's development/app-role rules and remains unverified against this app's dashboard warning banner.

### B. Telegram Business Bot (`telegram_business.py` — **Kifi Auto-Reply**, Primary Live Mode)

- **Separate bot from Escalation Bot:** uses `TELEGRAM_BUSINESS_BOT_TOKEN` / `TELEGRAM_BUSINESS_BOT_USERNAME` (enable **Secretary Mode**, formerly *Business Mode*, once in `@BotFather` — never reuse `TELEGRAM_BOT_TOKEN`).
- **Bot API 9.0+ permissions:** `TelegramBusinessBotAdapter` reads `conn.rights.can_reply` (`BusinessBotRights.can_reply`) first and only falls back to deprecated top-level `conn.can_reply` when `conn.rights is None`. Any extra sensitive rights enabled (e.g., `can_edit_name`, `can_transfer_stars`, `can_manage_stories`, `can_delete_all_messages`, `can_transfer_and_upgrade_gifts`) trigger a warning log without crashing.
- **Exact bot commands (`BUSINESS_BOT_COMMANDS`):** `/start` (supports `/start <token>` via `on_link_account`), `/status` (reads `connection_store.get_connection_by_user_chat_id()`), and `/help` (points users to `Telegram → Settings → Chat Automation` and the separate Escalation Bot). Startup **never** calls `set_my_description` / `set_my_short_description` so manual `@BotFather` copy stays intact.
- **Outbound guarantees:** `TelegramBusinessSender` always passes `business_connection_id=account_id` on every `send_chat_action` and `send_message`, splits bubbles safely to Telegram's **4,096 UTF-16 unit** limit, and never calls profile/story/gift/Star/delete methods.
- **Required `allowed_updates` (polling AND production webhook setup):**
  `["message", "business_connection", "business_message", "edited_business_message", "deleted_business_messages"]` (`BUSINESS_ALLOWED_UPDATES`).
- **Note:** MTProto (`telegram_mtproto.py`) remains optional (higher ban/session risk); prefer **Kifi Auto-Reply** (`business_bot`) for live auto-replies.

### C. App Lifespan Wiring (`LiveMessagePipeline`, `TelegramBusinessBotAdapter`, `OutboundSenderRegistry`)

```python
from live_adapters import (
    BUSINESS_ALLOWED_UPDATES,
    LiveMessagePipeline,
    MetaGraphSender,
    OutboundSenderRegistry,
    SlidingWindowDebouncer,
    TelegramBusinessBotAdapter,
    TelegramBusinessSender,
    WhatsAppCloudSender,
)

sender_registry = OutboundSenderRegistry()
sender_registry.register("messenger", MetaGraphSender(platform="messenger", account_resolver=account_resolver))
sender_registry.register("instagram", MetaGraphSender(platform="instagram", account_resolver=account_resolver))
sender_registry.register("whatsapp", WhatsAppCloudSender(account_resolver=account_resolver))  # BSUID + phone wa_id
sender_registry.register("telegram", TelegramBusinessSender())  # Always sends business_connection_id

business_adapter = TelegramBusinessBotAdapter(
    on_incoming=lambda ev: live_pipeline.handle_incoming(ev),
    on_link_account=link_business_account,
    connection_store=business_connection_store,
    resolve_owner_workspace=resolve_tg_owner_workspace,
)

live_pipeline = LiveMessagePipeline(
    account_resolver=account_resolver,
    dedup_store=dedup_store,
    control_store=control_store,
    history_provider=history_provider,
    debouncer=SlidingWindowDebouncer(),  # Swappable with Moncef's BurstDebouncer
    sender_registry=sender_registry,
    rag_bridge=rag_bridge,
    escalation_bot=escalation_bot,
    telegram_chat_id_provider=telegram_chat_id_provider,
    on_escalation_created=save_escalation_context,
)

# Webhook mode (production default):
# Register once at deploy time via: uv run python -m scripts.manage_telegram_webhooks --bot both set
# Expose POST /webhooks/telegram/business -> business_adapter.create_business_webhook_handler(...)
# On shutdown:
# await live_pipeline.shutdown()
# await business_wh.close()  # preserves webhook when TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN=false
```

### D. Closing the Loop: Escalation Bot `Approve` / `Edit Reply` → Original Platform

Inside `TelegramEscalationBot`'s `on_escalation_action(result)` callback, load the persisted `EscalationContext` for `result.escalation_id` and delegate directly to `live_pipeline.handle_escalation_action(result, context)` so human-approved replies reuse the exact same `OutboundSenderRegistry` (including `typing_on`, pacing, Instagram 1,000-byte UTF-8 splitting, and 24-hour window classification).

### E. Frontend Onboarding Specs & Cloud Blob ZIP Endpoint

- Expose `list_onboarding_specs()` (e.g., `GET /api/v1/integrations/onboarding-specs`) so the frontend Connect Channel UI reads one structured source of truth (`platform`, `mode`, `display_name`, `recommended`, `account_requirement`, `setup_steps`, `known_limits`, `note_for_launch`). `list_pre_launch_checklist()` exposes structured compliance items if needed by an admin screen.
- **Webhook Routes & Async DB Runtime (`app/routers/webhooks.py`, `app/services/webhook_runtime.py`):** `GET/POST /webhooks/meta/{messenger,instagram,whatsapp}` and `POST /webhooks/telegram/{escalation,business}` are now wired in `app/main.py` using SQLAlchemy-backed `DbAutoReplyControlStore`, `DbEscalationStateStore`, `DbBusinessConnectionStore`, `DbTelegramUpdateDedupStore`, `DbWebhookDeduplicationStore`, `DbAccountResolver`, `DbConversationHistoryProvider`, `DbTelegramChatIdProvider`, and `DbTelegramLinkHandler`. Hosted `REDIS_URL` remains recommended in serverless deployments for cross-invocation OTP/FSM/debouncer persistence.
- **Vercel Blob Large ZIP Upload (`POST /api/v1/integrations/zip/upload-url`):** Accepts `ZipBlobUploadRequest` (`persona_id`, `owner_name`, `blob_url`, optional `delete_url`), validates `https://*.blob.vercel-storage.com` against SSRF, streams up to `100 MB` (`MAX_ZIP_UPLOAD_BYTES`), deletes the temporary private blob immediately inside `finally:`, and enqueues the same `zip_upload` `IndexingJob` as `POST /api/v1/integrations/zip/upload`.

> *For business rules, console setup, legal/App Review, secret rotation, and launch cutover steps, see `PRODUCTION_LAUNCH_GUIDE.md`.*

---

## 6. Environment Variables Reference

| Variable | Module | Description |
|---|---|---|
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REDIRECT_URI` | `auth` | Google OAuth 2.0 credentials |
| `META_APP_ID` / `META_APP_SECRET` | `app` / `live_adapters` | Meta Business App credentials & webhook HMAC-SHA256 / `signed_request` secret |
| `META_CHANNEL_REDIRECT_URI` | `live_adapters` | Dedicated OAuth callback URI for Meta channel connections (must never point to `/webhooks/meta/*`) |
| `META_IG_APP_ID` / `META_IG_APP_SECRET` | `live_adapters` | Optional Instagram App credentials if standalone IG Login uses a child app ID/secret (default to `META_APP_ID`/`SECRET`) |
| `META_IG_UNIFIED_LOGIN_CONFIG_ID` | `live_adapters` | Facebook Login for Business `config_id` for Instagram Unified Login |
| `META_WHATSAPP_EMBEDDED_SIGNUP_CONFIG_ID` | `live_adapters` | Facebook Login for Business `config_id` for WhatsApp Embedded Signup |
| `PUBLIC_BASE_URL` | `live_adapters` | Public HTTPS base URL (`ngrok` in local dev, API domain in prod) |
| `META_MESSENGER_WEBHOOK_URL` / `META_INSTAGRAM_WEBHOOK_URL` / `META_WHATSAPP_WEBHOOK_URL` | `live_adapters` | Copy-paste URLs for Meta's 3 webhook panels (auto-derived from `PUBLIC_BASE_URL` when blank) |
| `META_WEBHOOK_VERIFY_TOKEN` | `live_adapters` | Shared secret verified on all 3 `GET /webhooks/meta/{platform}` challenges |
| `META_MESSENGER_VERIFY_TOKEN` / `META_INSTAGRAM_VERIFY_TOKEN` / `META_WHATSAPP_VERIFY_TOKEN` | `live_adapters` | Optional per-product verify token overrides (fall back to `META_WEBHOOK_VERIFY_TOKEN`) |
| `META_GRAPH_API_VERSION` | `live_adapters` | Meta Graph API version prefix (default `v27.0`) |
| `META_IG_GRAPH_BASE_URL` | `live_adapters` | Standalone Instagram Login Graph base URL (`https://graph.instagram.com`); `"facebook_page"` and `"unified_login"` modes route to `META_FB_GRAPH_BASE_URL` |
| `META_FB_GRAPH_BASE_URL` | `live_adapters` | Messenger / Page-linked IG / Unified Login Graph base URL (default `https://graph.facebook.com`) |
| `WHATSAPP_CLOUD_API_BASE_URL` | `live_adapters` | WhatsApp Cloud API base URL (default `https://graph.facebook.com`) |
| `META_MESSENGER_ACCESS_TOKEN` / `META_INSTAGRAM_ACCESS_TOKEN` | `webhook_runtime` | Optional local/dev Page or IG access token overrides when `SocialProvider` DB rows are not configured yet |
| `WHATSAPP_TEST_PHONE_NUMBER_ID` / `WHATSAPP_TEST_ACCESS_TOKEN` | `live_adapters` | Optional local WhatsApp Cloud API test helpers (leave blank in shared envs) |
| `LIVE_DEBOUNCE_SECONDS` | `live_adapters` | Sliding debounce window in seconds (default `3.0`) |
| `LIVE_TYPING_DELAY_MIN_S` / `LIVE_TYPING_DELAY_MAX_S` | `live_adapters` | Inter-bubble typing delay bounds in seconds (default `0.4` / `1.2`) |
| `LIVE_MAX_BURST_MESSAGES` | `live_adapters` | Maximum messages merged per burst flush (default `10`) |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` | `integrations` / `live_adapters` | Telegram MTProto API credentials (optional fallback) |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_BOT_USERNAME` | `telegram_bot` | Escalation & 3-level auto-reply control bot |
| `TELEGRAM_BUSINESS_BOT_TOKEN` / `TELEGRAM_BUSINESS_BOT_USERNAME` | `live_adapters` | Central **Kifi Auto-Reply** bot (separate from `TELEGRAM_BOT_TOKEN`) |
| `TELEGRAM_TRANSPORT` | `telegram_bot` / `live_adapters` | `webhook` (production default) or `polling` (local CLI scripts only) |
| `TELEGRAM_WEBHOOK_SECRET` / `TELEGRAM_BUSINESS_WEBHOOK_SECRET` | `telegram_bot` / `live_adapters` | Separate 1–256 char `[A-Za-z0-9_-]` secrets for `X-Telegram-Bot-Api-Secret-Token` |
| `TELEGRAM_ESCALATION_WEBHOOK_URL` / `TELEGRAM_BUSINESS_WEBHOOK_URL` | `telegram_bot` / `live_adapters` | Full HTTPS webhook URLs (auto-derived from `PUBLIC_BASE_URL` when blank) |
| `TELEGRAM_WEBHOOK_MAX_CONNECTIONS` | `telegram_bot` / `live_adapters` | Max simultaneous webhook connections (1–100, default `40`) |
| `TELEGRAM_DROP_PENDING_UPDATES` | `telegram_bot` / `live_adapters` | Drop queued updates on `set_webhook` (default `false`) |
| `TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN` | `telegram_bot` / `live_adapters` | Delete webhook during `close()` (keep `false` in prod) |
| `RAG_WS_URL` | `rag_bridge` | RAG WebSocket URL (default `ws://localhost:8001/ws/inference`) |
| `RAG_WS_API_KEY` | `rag_bridge` | Shared bearer token for `/ws/inference` handshake |
| `BLOB_READ_WRITE_TOKEN` | `app` / `frontend` | Optional private Vercel Blob token for `> 4 MB` ZIP uploads (required on `kifi-dz`; optional on `kifi-backend` when presigned `delete_url` is supplied) |
