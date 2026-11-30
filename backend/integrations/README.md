# Social Integrations Guide (Telegram MTProto & Reddit OAuth2)

## Overview

`backend/integrations/` provides standalone, framework-agnostic async services for connecting external messaging sources to Kifi:

- **Telegram MTProto (`integrations/telegram.py`)**: Phone OTP + optional 2FA handshake using `telethon` with in-memory `StringSession` (never `.session` SQLite files), dialog listing, and text history extraction.
- **Reddit OAuth2 (`integrations/reddit.py`)**: OAuth2 permanent authorization-code flow using `httpx.AsyncClient` with a mandatory descriptive `User-Agent`, token refresh, user profile lookup, and paginated Private Message (PM) thread reconstruction.

Like `backend/auth/`, this package contains **no** web framework, FastAPI routes, database ORM models, or UI code. Extracted messages are **not** stored in PostgreSQL—they are passed directly to the **RAG ingestion pipeline** (cleaning, 120s burst debouncing, chunking, and Qdrant/Milvus vector indexing).

---

## Team Responsibilities Matrix

| Concern | Integrations (`backend/integrations/`) | Backend Engineer (FastAPI Routes) | RAG Engineer (`knowledge_pipeline` / Vector DB) | Database Engineer (PostgreSQL / ORM) |
|---|---|---|---|---|
| Telegram OTP/2FA & history extraction | Owns | Calls service functions | Consumes extracted messages | Not responsible |
| Reddit OAuth2 & PM extraction | Owns | Calls service functions | Consumes extracted PM threads | Not responsible |
| Ephemeral `temp_session` & `phone_code_hash` | Returns to caller | Stores in short-lived Redis/cache (TTL) | Not responsible | Optional fallback only if no Redis |
| Reddit CSRF `state` | Not responsible | Generates & verifies via `auth.security` | Not responsible | Not responsible |
| Persistent `session_string` & Reddit tokens | Never stores | Passes to DB service; never leaks to client | Not responsible | Encrypts & persists in `social_connections` |
| Message content storage | Never stores | Forwards extracted messages to RAG worker | Cleans, chunks & indexes into Qdrant/Milvus | **Does NOT store messages** |
| Whitelist / selected conversations | Lists dialogs / threads | Reads/writes selections | Filters/indexes selected chats | Stores `contact_whitelist` (`chat_id` / `thread_id`) |

---

## 1. For the Backend Engineer: FastAPI Routes & Flow Orchestration

All functions below can be imported directly from `integrations`:

```python
from integrations import (
    IntegrationConfigError,
    RedditAPIError,
    RedditRateLimitError,
    RedditTokenError,
    TelegramAuthError,
    TelegramIntegrationError,
    TelegramRateLimitError,
    exchange_reddit_code,
    fetch_reddit_pms,
    fetch_telegram_history,
    get_reddit_auth_url,
    get_reddit_user_profile,
    list_telegram_dialogs,
    refresh_reddit_token,
    send_telegram_code,
    verify_telegram_2fa,
    verify_telegram_code,
)
```

### Recommended Exception -> HTTP Status Mapping

Never expose `temp_session`, `session_string`, `access_token`, `refresh_token`, or raw provider secrets in HTTP responses or logs.

| Exception | HTTP Status | Recommended Client Behavior |
|---|---|---|
| `TelegramAuthError` | `400` or `401` | Invalid phone number, invalid/expired OTP code, bad 2FA password, or expired session; prompt re-auth. |
| `TelegramRateLimitError` | `429` | Set `Retry-After: str(exc.retry_after)` header when `exc.retry_after` is present. |
| `TelegramIntegrationError` | `502` | Upstream Telegram RPC error; log server-side and return generic upstream error. |
| `RedditTokenError` | `400` or `401` | Invalid/expired authorization code or revoked refresh token; restart Reddit OAuth. |
| `RedditRateLimitError` | `429` | Rate limit reached on Reddit API; retry later. |
| `RedditAPIError` | `502` | Upstream Reddit API failure; log server-side and return generic upstream error. |
| `IntegrationConfigError` | `500` | Missing env vars on server; alert ops without leaking details to client. |

---

### A. Telegram MTProto Routes

1. **`POST /api/v1/integrations/telegram/send-code`** (authenticated user)
   - Input: `{"phone_number": "+213..."}`
   - Calls `sent = await send_telegram_code(phone_number)` -> `{"phone_code_hash": str, "temp_session": str}`.
   - Store `{"phone_number": phone_number, "phone_code_hash": sent["phone_code_hash"], "temp_session": sent["temp_session"]}` **server-side** in Redis (`tg:challenge:{user_id}:{challenge_id}`, TTL `600`s).
   - Return `{"challenge_id": challenge_id, "status": "code_sent"}` (**never** return `temp_session` or `phone_code_hash` to the browser).

2. **`POST /api/v1/integrations/telegram/verify-code`** (authenticated user)
   - Input: `{"challenge_id": "...", "code": "12345"}`
   - Load challenge from Redis and call `await verify_telegram_code(...)`.
   - If `result["status"] == "2fa_required"`: update `temp_session` in Redis and return `{"status": "2fa_required", "challenge_id": challenge_id}`.
   - If `result["status"] == "authenticated"`: delete the Redis key, persist encrypted `result["session_string"]` + `result["user_info"]` via DB service, and return `{"status": "authenticated", "account": result["user_info"]}`.

3. **`POST /api/v1/integrations/telegram/verify-2fa`** (authenticated user)
   - Input: `{"challenge_id": "...", "password": "..."}`
   - Load `temp_session` from Redis, call `await verify_telegram_2fa(password, temp_session)`, delete Redis key, persist encrypted `session_string` + `user_info`, and return `{"status": "authenticated", "account": result["user_info"]}`.

4. **`GET /api/v1/integrations/telegram/dialogs`** (authenticated user)
   - Load & decrypt `session_string` from DB, call `await list_telegram_dialogs(session_string, limit=100)`, and return the dialog list for the Conversation Selector UI.

5. **`POST /api/v1/integrations/telegram/ingest`** (authenticated user -> async RAG worker)
   - Input: `{"persona_id": "uuid", "dialogs": [{"chat_id": 123, "name": "Ayoub"}], "limit": 500}`
   - Load & decrypt `session_string` from DB, enqueue background task that calls `await fetch_telegram_history(session_string, chat_id, limit)` and streams the messages directly into the **RAG ingestion pipeline** (do not insert messages into PostgreSQL).

#### Example Telegram Route Pseudocode

```python
from uuid import uuid4

from fastapi import Depends, HTTPException
from integrations import (
    TelegramAuthError,
    TelegramRateLimitError,
    fetch_telegram_history,
    send_telegram_code,
    verify_telegram_code,
)


async def tg_send_code(phone_number: str, current_user=Depends(...)):
    try:
        sent = await send_telegram_code(phone_number)
    except TelegramRateLimitError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        raise HTTPException(status_code=429, detail=str(exc), headers=headers) from exc
    except TelegramAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    challenge_id = str(uuid4())
    await redis_client.set_json(
        f"tg:challenge:{current_user.id}:{challenge_id}",
        {"phone_number": phone_number, **sent},
        ex=600,
    )
    return {"status": "code_sent", "challenge_id": challenge_id}


async def tg_verify_code(challenge_id: str, code: str, current_user=Depends(...)):
    key = f"tg:challenge:{current_user.id}:{challenge_id}"
    cached = await redis_client.get_json(key)
    if not cached:
        raise HTTPException(status_code=400, detail="Verification session expired")

    try:
        result = await verify_telegram_code(
            phone_number=cached["phone_number"],
            code=code,
            phone_code_hash=cached["phone_code_hash"],
            temp_session=cached["temp_session"],
        )
    except TelegramAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result["status"] == "2fa_required":
        cached["temp_session"] = result["temp_session"]
        await redis_client.set_json(key, cached, ex=600)
        return {"status": "2fa_required", "challenge_id": challenge_id}

    await redis_client.delete(key)
    await db_service.upsert_telegram_connection(
        user_id=current_user.id,
        session_string=result["session_string"],
        user_info=result["user_info"],
    )
    return {"status": "authenticated", "account": result["user_info"]}
```

---

### B. Reddit OAuth2 & PM Ingestion Routes

1. **`GET /api/v1/integrations/reddit/login`** (authenticated user)
   - Generate `state = generate_state()` from `auth.security`, save `reddit:state:{state} -> user_id` in Redis (`ex=600`), and redirect to `get_reddit_auth_url(state)`.

2. **`GET /api/v1/integrations/reddit/callback`**
   - Validate `state` via `verify_state`, call `tokens = await exchange_reddit_code(code)` and `profile = await get_reddit_user_profile(tokens["access_token"])`, persist encrypted connection tokens in DB, and redirect to the frontend allow-listed URL.

3. **`POST /api/v1/integrations/reddit/ingest`** (authenticated user -> async RAG worker)
   - Load Reddit connection from DB; if `token_expires_at <= now() + 60s`, call `await refresh_reddit_token(refresh_token)` and update encrypted tokens in DB.
   - Enqueue background task that calls `pms = await fetch_reddit_pms(access_token, max_pages=10)` and forwards the normalized PM threads straight into the **RAG ingestion pipeline**.

---

## 2. For the RAG Engineer: Payload Contracts & Pipeline Mapping

Extracted messages go directly into `knowledge_pipeline` (cleaning -> 120s burst debouncing -> chunking -> Qdrant/Milvus embedding), **not** PostgreSQL.

### Exact Outputs Produced by `backend/integrations/`

#### A. Telegram (`fetch_telegram_history`)
Returns `list[dict]` (only non-empty text messages; media-only/empty messages are skipped):

```python
{
    "id": int,                 # Telegram message ID
    "sender_id": int | None,   # Telegram peer/sender ID
    "is_me": bool,             # True if authored by the authenticated Kifi user
    "text": str,               # Raw text body (not yet sanitized/debounced)
    "timestamp": str | None,   # ISO-8601 UTC timestamp, e.g. "2026-11-30T12:00:00+00:00"
}
```

#### B. Reddit (`fetch_reddit_pms`)
Returns `list[dict]` already deduplicated, grouped consecutively by `thread_id` (`first_message_name`), and sorted chronologically (`created_utc` ascending):

```python
{
    "id": str,                 # Reddit fullname/ID, e.g. "t4_abc123"
    "thread_id": str,          # Root message fullname ("first_message_name" or "name")
    "author": str | None,      # Sender Reddit username
    "dest": str | None,        # Recipient Reddit username
    "is_me": bool,             # True if authored by the authenticated Reddit user
    "subject": str,            # PM subject
    "body": str,               # Raw PM markdown/text body
    "created_utc": float,      # Unix timestamp in seconds (UTC)
}
```

---

### Mapping into `MessagesDocument` (`knowledge_pipeline/steps/clean.py`)

The `clean_messages` ZenML step expects `MessagesDocument(participant_name=..., messages=[...])` where each message has `sender_name`, `timestamp_ms` (int milliseconds), and `content` (str).

#### 1. Telegram -> `MessagesDocument` adapter

```python
from datetime import datetime


def telegram_to_messages_document(
    dialog_name: str,
    owner_name: str,
    raw_messages: list[dict],
) -> dict:
    """Adapt fetch_telegram_history() output for clean_messages()."""
    converted = []
    for msg in raw_messages:
        ts_str = msg.get("timestamp")
        if not ts_str or not msg.get("text"):
            continue
        ts_ms = int(datetime.fromisoformat(ts_str).timestamp() * 1000)
        sender = owner_name if msg["is_me"] else (dialog_name or str(msg.get("sender_id") or "unknown"))
        converted.append(
            {
                "sender_name": sender,
                "timestamp_ms": ts_ms,
                "content": msg["text"],
            }
        )
    return {"participant_name": dialog_name, "messages": converted}
```

#### 2. Reddit -> `MessagesDocument` adapter (one document per `thread_id`)

```python
from collections import defaultdict


def reddit_pms_to_messages_documents(owner_username: str, raw_pms: list[dict]) -> list[dict]:
    """Group fetch_reddit_pms() output by thread_id for clean_messages()."""
    by_thread: dict[str, list[dict]] = defaultdict(list)
    for pm in raw_pms:
        by_thread[pm["thread_id"]].append(pm)

    docs = []
    for thread_messages in by_thread.values():
        participant = next(
            (
                (pm["dest"] if pm["is_me"] else pm["author"])
                for pm in thread_messages
                if (pm["dest"] if pm["is_me"] else pm["author"])
            ),
            "unknown",
        )
        converted = [
            {
                "sender_name": pm["author"] or (owner_username if pm["is_me"] else participant),
                "timestamp_ms": int(pm["created_utc"] * 1000),
                "content": pm["body"],
            }
            for pm in thread_messages
            if pm.get("body")
        ]
        docs.append({"participant_name": participant, "messages": converted})
    return docs
```

### Important RAG Pipeline Alignment Notes

1. **1-on-1 vs. Group chats (`clean.py` Step 1):**
   - `clean_messages` drops documents with `> 2` unique `sender_name` values.
   - Only pass `is_user=True` Telegram dialogs (from `list_telegram_dialogs`) into the persona style-training pipeline; route `is_group=True` dialogs to the **Group Chat Summarizer** instead.
2. **Minimum message threshold (`clean.py` Step 2):**
   - `clean_messages` currently skips documents with `< 100` raw messages. Reddit PM threads (and shorter Telegram chats) may have fewer than 100 messages per thread—the RAG pipeline may need a source-aware threshold (or combine threads per persona/source) so valid Reddit PM threads are not dropped.
3. **Burst debouncing & PII filtering (`clean.py` Step 3–4):**
   - `timestamp_ms` must be an `int` in milliseconds so `clean_messages`'s `120_000` ms (2-minute) same-sender burst merger works accurately.
   - Both `fetch_telegram_history` and `fetch_reddit_pms` return raw text—always pass them through the PII/profanity sanitization step before embedding.
4. **Vector DB metadata isolation:**
   - Tag every indexed chunk in Qdrant/Milvus with:
     `{"user_id": str(user_id), "persona_id": str(persona_id), "platform": "telegram" | "reddit"}`
     (plus `"thread_id"` or `"chat_id"` for source traceability and deletion).

---

## 3. For the Database Engineer: What PostgreSQL Stores (Credentials & Whitelist Only)

**Important:** **Do NOT create tables for chat messages or PM bodies.** Message histories are transient during extraction and are indexed only in the vector database by the RAG pipeline.

PostgreSQL only needs to store **connection state/credentials** (so users stay connected for re-syncing, group summarization, and live social egress) and **whitelist selections**:

### A. Recommended `social_connections` Table

Keep login-only `oauth_accounts` (from `backend/auth/README.md`) separate from `social_connections`, because `social_connections` holds encrypted access credentials for connected platforms:

```sql
CREATE TABLE social_connections (
    id                        BIGSERIAL PRIMARY KEY,
    user_id                   BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider                  TEXT NOT NULL CHECK (provider IN ('telegram', 'reddit')),
    external_user_id          TEXT NOT NULL,     -- str(user_info["id"]) or profile["id"]
    external_username         TEXT,              -- Telegram @username or Reddit name
    encrypted_session_string  TEXT,              -- Telegram StringSession (Fernet/KMS encrypted)
    encrypted_access_token    TEXT,              -- Reddit OAuth2 access_token (encrypted)
    encrypted_refresh_token   TEXT,              -- Reddit OAuth2 refresh_token (encrypted)
    token_expires_at          TIMESTAMPTZ,       -- Reddit token expiry timestamp
    granted_scope             TEXT,              -- Reddit granted scope string
    status                    TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'expired', 'revoked')),
    last_synced_at            TIMESTAMPTZ,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, provider, external_user_id)
);

CREATE INDEX social_connections_user_provider_idx
    ON social_connections (user_id, provider);
```

### B. Alignment Notes for Existing / Planned Tables

1. **`contact_whitelist` (`external_chat_id`):**
   - For Telegram dialogs (`list_telegram_dialogs`), `chat_id` can be a negative 64-bit integer for groups/supergroups (e.g., `-1001234567890`). Store `external_chat_id` as `TEXT` (recommended, since Reddit uses string usernames/IDs like `"t4_abc123"`).
2. **Encryption at rest:**
   - Encrypt `session_string`, `access_token`, and `refresh_token` before writing to PostgreSQL; never store them in plaintext or log them.
3. **Account Purge (`ON DELETE CASCADE`):**
   - Deleting a row from `users` must cascade-delete `social_connections` (and `contact_whitelist`), matching Kifi's Data Sovereignty requirement.

---

## 4. Environment Variables Reference

| Variable | Provider | Required | Example |
|---|---|---|---|
| `TELEGRAM_API_ID` | Telegram | Yes (Telegram) | `12345678` |
| `TELEGRAM_API_HASH` | Telegram | Yes (Telegram) | `0123456789abcdef0123456789abcdef` |
| `REDDIT_CLIENT_ID` | Reddit | Yes (Reddit) | `your-reddit-app-client-id` |
| `REDDIT_CLIENT_SECRET` | Reddit | Yes (Reddit) | `your-reddit-app-client-secret` |
| `REDDIT_REDIRECT_URI` | Reddit | Yes (Reddit) | `http://localhost:3000/auth/reddit/callback` |
| `REDDIT_USER_AGENT` | Reddit | Recommended | `web:kifi-app:v1.0.0 (by /u/kifi_dev)` |
