# Database Engineer Integration Guide (Mouatez)

> **⚠️ PERMANENT CHANGE — REDDIT REMOVED:** Reddit has been permanently dropped from Kifi. Active live platforms are strictly **`telegram`**, **`instagram`**, **`messenger`**, and **`whatsapp`**.
>
> **DB / Ingestion cleanup list (coordinate with Chouaib's `app/` removal PR):**
> - `backend/db/models.py` (lines 7, 78, 85, 109, 113, 348, 484, 487: remove `reddit` from `SourcePlatform` / `SocialProvider` enums and docstrings via a new Alembic migration — do **not** rewrite old applied migrations unless resetting dev DB).
> - `backend/db/migrations/versions/` (`a1b2c3d4e5f6`, `6db3ce4499b5`, `d1e2f3a4b5c6`: historical migrations referencing `reddit` enum value).
> - `backend/ingestion/zip_parser/models.py` (line 20: remove `reddit` from docstring).

> Living reference for PostgreSQL / SQLAlchemy models, account linking, encrypted social credentials, and the cleaned `data_warehouse` flow across `auth/`, `integrations/`, `telegram_bot/`, `live_adapters/`, and `rag_bridge/`. Keep appending schema revisions here as sprints progress.

---

## Core Architecture & Data Flow

1. **PostgreSQL schema hierarchy (`backend/db/models.py`):**
   `users` -> `personas` -> `accounts` -> `data_warehouse` (`Message` model), all using `ON DELETE CASCADE` for Account Purge.
2. **Message Ingestion Flow (All Active Sources: ZIP, Telegram):**
   - Extract raw messages (from `ingestion/zip_parser` or `integrations/telegram`).
   - Run `clean_messages()` (`knowledge_pipeline/steps/clean.py`) **first**.
   - Store the **cleaned** messages in PostgreSQL **`data_warehouse`** with `is_selected` (`bool`).
   - Display cleaned conversations to the user so they choose which conversations to include (`is_selected = True`).
   - Push only the user-selected conversations from `data_warehouse` into the **RAG pipeline** (chunking -> embedding -> Qdrant/Milvus).
3. **Credential Storage Policy:**
   - **Never store persistent Telegram `StringSession` in Redis.** Redis is strictly for short-lived OTP challenges (`tg:challenge:*`) and temporary link tokens.
   - Persist encrypted Telegram `StringSession` (optional MTProto fallback) in **PostgreSQL** (`accounts` or `social_connections`).

---

## 1. OAuth SSO Account Linking (`backend/auth/`)

### Normalized Contract (`OAuthUserProfile`)

`GoogleOAuth.get_user_profile(code)` and `MetaOAuth.get_user_profile(code)` return a Pydantic v2 `OAuthUserProfile`:

| Field | Type | Meaning |
|---|---|---|
| `provider` | `"google" \| "meta"` | OAuth provider name |
| `provider_user_id` | `str` | Google `sub` or Meta `id` (authoritative external key) |
| `email` | `str \| None` | Provider email; Meta may omit it |
| `name` | `str \| None` | Provider display name |
| `avatar_url` | `str \| None` | Profile image URL |

### Current `users` Table Alignment (`db/models.py`)

`User` uses UUID primary keys (`id: uuid.UUID`) and stores `auth_provider` (`local` | `google` | `meta`) and `provider_user_id`.

### Account-Linking Rules

1. Lookup by `(User.auth_provider == provider, User.provider_user_id == profile.provider_user_id)` first.
2. Only link by `lower(User.email)` when `profile.email` is verified and you explicitly guard against cross-provider account takeover (never silently log a local/password user in via an unverified email match).
3. If Meta omits `email`, **never** attempt email matching—resolve strictly by `(auth_provider, provider_user_id)`.

---

## 2. Storing Encrypted Telegram & Reddit Credentials in PostgreSQL (`backend/integrations/`)

Currently, `backend/db/models.py` defines `accounts` (`acc_id`, `persona_id`, `source`, `acc_name`, `zip_path`, `created_at`) without credential columns, which caused `app/services/social_store.py` to temporarily store encrypted tokens in Redis.

**Required DB Revision:** Add encrypted credential storage in PostgreSQL (either directly on `accounts` or in a `social_connections` table linked to `users.id` / `accounts.acc_id` with `ON DELETE CASCADE`):

### Exact Outputs from `backend/integrations/` Needed by DB

- **Telegram (`verify_telegram_code` / `verify_telegram_2fa`):**
  - `session_string: str` (Telethon `StringSession`)
  - `user_info`: `{"id": int, "username": str | None, "first_name": str | None, "last_name": str | None, "phone": str | None}`
- **Reddit (`exchange_reddit_code` / `refresh_reddit_token` & `get_reddit_user_profile`):**
  - Tokens: `{"access_token": str, "refresh_token": str | None, "expires_in": int, "scope": str}`
  - Profile: `{"id": str, "name": str}`

### Recommended Columns / Table Migration

```sql
CREATE TABLE social_connections (
    id                        UUID PRIMARY KEY,
    user_id                   UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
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

CREATE INDEX ix_social_connections_user_provider
    ON social_connections (user_id, provider);
```

*(Alternatively, if credentials are scoped per persona/account, add `encrypted_session_string`, `encrypted_access_token`, `encrypted_refresh_token`, `token_expires_at`, `external_user_id`, and `status` as nullable columns on `accounts`.)*

---

## 3. Mapping Cleaned Messages into `data_warehouse` (`Message` Model)

`data_warehouse` (`backend/db/models.py`) stores the **cleaned** messages returned by `clean_messages()` so the Conversation Selector UI can toggle `is_selected`:

| `data_warehouse` Column | Value from Cleaned Telegram / Reddit / ZIP Data |
|---|---|
| `acc_id` | `Account.acc_id` (UUID FK -> `accounts.acc_id`, `ON DELETE CASCADE`) |
| `conversation_id` | Telegram `str(dialog["chat_id"])` (note negative 64-bit group IDs fit `String(255)`), Reddit `thread_id` (`"t4_..."`), or ZIP `conversation_id` |
| `sender_name` | `cleaned_msg["sender_name"]` |
| `is_from_user` | `bool` (`cleaned_msg["sender_name"] == owner_name`) |
| `message` | `cleaned_msg["content"]` |
| `sent_at` | `datetime.fromtimestamp(cleaned_msg["timestamp_ms"] / 1000, tz=UTC)` |
| `is_selected` | Default `True` (or updated via Conversation Selector UI before pushing to RAG) |

### Security & Data Sovereignty Rules

1. **Encryption at rest & session revocation:**
   - Encrypt `session_string`, `access_token`, and `refresh_token` via KMS/Fernet before persisting; never store or log plaintext credentials.
   - When a user disconnects an integration (or `TelegramAuthError` indicates revocation in **Telegram → Settings → Devices**), set `status = 'revoked'` / `'expired'` and clear encrypted credentials.
2. **Account Purge (`ON DELETE CASCADE`):**
   - Deleting a row in `users` must cascade-delete `personas` -> `accounts` -> `data_warehouse` plus `social_connections` in one transaction alongside vector DB deletion.

---

## 4. Bidirectional Telegram Escalation Bot Schema (`backend/telegram_bot/`)

To back `TelegramEscalationBot`'s injectable `EscalationStateStore` across restarts and multiple workers (and enforce strict one-time idempotency in SQL transactions), add the following entities/columns:

### A. User / Workspace Telegram Link Columns

On `users` (or workspace notification settings):
- `telegram_chat_id`: `BIGINT NULL UNIQUE` (indexed) — linked recipient chat ID authorized to tap buttons and send edits.
- `telegram_username`: `VARCHAR(255) NULL` — optional `@username` without leading `@`.

### B. Short-Lived Linking Tokens (`telegram_link_tokens` or Redis)

- **Recommended (Redis):** `tg:bot:link:<token> -> {"user_id": "..."}` with TTL `600s` (deleted atomically on first `/start <token>`).
- **Alternative (PostgreSQL `telegram_link_tokens`):** `token` (PK or unique hash), `user_id` (FK -> `users.id ON DELETE CASCADE`), `expires_at TIMESTAMPTZ`, `used_at TIMESTAMPTZ NULL`.

### C. Persistent Escalations & Idempotency Table (`escalations`)

Matches `EscalationRecord` in `backend/telegram_bot/state.py`:

```sql
CREATE TABLE escalations (
    id                    UUID PRIMARY KEY,                 -- <= 57 UTF-8 bytes; sent as escalation_id
    workspace_id          UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    persona_id            UUID REFERENCES personas(id) ON DELETE SET NULL,
    owner_chat_id         BIGINT NOT NULL,                  -- ownership guard on taps & Edit FSM
    platform              VARCHAR(32) NOT NULL,             -- 'telegram' | 'instagram' | 'messenger'
    contact_id            VARCHAR(255) NOT NULL,
    contact_name          VARCHAR(255) NOT NULL,
    reason                TEXT NOT NULL,
    confidence            DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    suggested_draft       TEXT,
    alert_chat_id         BIGINT,
    alert_message_id      BIGINT,
    alert_html_text       TEXT,
    status                VARCHAR(16) NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'editing', 'resolved')),
    resolved_action       VARCHAR(16)
                            CHECK (resolved_action IN ('approve', 'edit', 'take_over')),
    custom_reply_text     TEXT,
    auto_reply_message_id BIGINT,
    auto_reply_decided    BOOLEAN NOT NULL DEFAULT FALSE,
    auto_reply_keep       BOOLEAN,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at           TIMESTAMPTZ
);
```

- **Transactional idempotency guard:** Resolve escalations using a conditional update (`UPDATE escalations SET status = 'resolved', resolved_action = :action, resolved_at = now() WHERE id = :id AND status != 'resolved'`). Reject duplicate taps/edits when `rowcount == 0` so replays or cross-worker races can never double-send a reply.
- **One-time auto-reply decision guard:** Update with `WHERE id = :id AND auto_reply_decided = FALSE`.

### D. Non-Destructive 3-Level Auto-Reply Control Schema

Matches `AutoReplyControlStore` and `resolve_effective_status()` in `backend/telegram_bot/auto_reply.py`. A contact named `"Ahmed"` on Instagram must stay completely independent from `"Ahmed"` on Telegram, and pausing/resuming global or platform scopes must **never** overwrite individual contact rows underneath.

1. **Global workspace flag** (on `users` or `workspace_settings`):
   - `global_auto_reply_paused BOOLEAN NOT NULL DEFAULT FALSE`
2. **Per-platform flags (`platform_auto_reply_settings`):**

```sql
CREATE TABLE platform_auto_reply_settings (
    workspace_id  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    platform      VARCHAR(32) NOT NULL,   -- 'telegram' | 'instagram' | 'messenger'
    is_paused     BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, platform)
);
```

3. **Per-contact flags (`contact_auto_reply_settings`):**

```sql
CREATE TABLE contact_auto_reply_settings (
    workspace_id  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    platform      VARCHAR(32) NOT NULL,
    contact_id    VARCHAR(255) NOT NULL,
    display_name  VARCHAR(255) NOT NULL,
    handle        VARCHAR(255),
    status        VARCHAR(24) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'paused_manual', 'paused_until')),
    paused_until  TIMESTAMPTZ,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, platform, contact_id)
);
```

- **Strict precedence (evaluated read-only via `resolve_effective_status`):** `global_paused` → `platform_paused[platform]` → contact `status` (`paused_manual` or future `paused_until`; expired `paused_until` evaluates as `active`).
- **Cascade delete:** All three scopes cascade cleanly when a row in `users` is purged.
- Set contact `status = 'paused_manual'` on `Take Over` or `Stop Auto-Reply`, and `'active'` on `Continue Auto-Reply` or `/paused` resume (clearing `paused_until = NULL`).

---

## 5. Live Social Connectors Persistence Contracts (`backend/live_adapters/`)

To replace the in-memory defaults inside `backend/live_adapters/interfaces.py`, provide these four DB/Redis-backed contracts:

### A. `AccountResolver` & `business_connections` (Telegram **Kifi Auto-Reply** / Secretary Mode)

```sql
CREATE TABLE business_connections (
    business_connection_id VARCHAR(255) PRIMARY KEY,
    workspace_id           UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_user_id          BIGINT NOT NULL,
    user_chat_id           BIGINT NOT NULL,
    is_enabled             BOOLEAN NOT NULL DEFAULT TRUE,
    can_reply              BOOLEAN NOT NULL DEFAULT FALSE,
    rights                 JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_business_connections_workspace_id
    ON business_connections (workspace_id);
CREATE INDEX ix_business_connections_user_chat_id
    ON business_connections (user_chat_id);
```

- **Bot API 9.0+ mapping:** `can_reply` is populated from `BusinessConnection.rights.can_reply` first (only falling back to deprecated top-level `BusinessConnection.can_reply` when `rights` is `None`). Persist the full `rights` JSONB so `/status` can warn users if extra sensitive permissions beyond **Reply to Messages** are enabled.
- Implement `get_connection_by_user_chat_id(user_chat_id: int) -> BusinessConnectionRecord | None` alongside `upsert_connection` and `get_connection` so `/status` can report `Chat Automation` state without scanning the table.

- `resolve_account(platform, account_id) -> (workspace_id, persona_id) | None`: maps connected Meta Page ID / IG Business ID / **WhatsApp `phone_number_id`** / Telegram `business_connection_id` or account ID to the owning Kifi tenant and active persona.
- `get_outbound_token(workspace_id, platform, account_id) -> str | None`: returns the decrypted Meta Page/IG/WhatsApp System User access token (or Telethon `StringSession` from `social_connections` for optional MTProto fallback).
- Store `meta_auth_mode` (`'instagram_login'` | `'facebook_page'`) on connected Meta accounts so `MetaGraphSender` selects `graph.instagram.com` vs. `graph.facebook.com/{version}` accurately.
- **WhatsApp BSUID contacts (2026 requirement):** On `contacts` / `contact_auto_reply_settings` for `platform = 'whatsapp'`, store **BSUID (`user_id` / `from_user_id`, e.g., `US.13491208655302741918`) as the primary `contact_id`** whenever present, alongside a **nullable `wa_id` (phone number) column** because username-adopted WhatsApp users omit `from` / `wa_id` from webhooks. On outbound replies, `WhatsAppCloudSender` sends `{"recipient": bsuid}` for BSUIDs and `{"to": wa_id}` for phone numbers.

### B. `DeduplicationStore` (`processed_webhook_events`)

Prevents duplicate replies when Meta retries webhooks:

```sql
CREATE TABLE processed_webhook_events (
    platform    VARCHAR(32) NOT NULL,
    account_id  VARCHAR(255) NOT NULL,
    message_id  VARCHAR(255) NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (platform, account_id, message_id)
);
CREATE INDEX ix_processed_webhook_events_expires_at
    ON processed_webhook_events (expires_at);
```

- Insert with `ON CONFLICT DO NOTHING RETURNING 1` (returns `True` if newly inserted, `False` if duplicate). Run periodic cleanup deleting rows where `expires_at <= now()` (or back this with Redis `SET key 1 NX EX 3600`).

### C. `ConversationHistoryProvider` Query Contract
- `get_recent_history(key: ContactKey, limit: int = 20) -> list[dict]`
- Return the **last `limit` messages ordered chronologically (oldest → newest)** as:
  `{"sender": str, "text": str, "timestamp": "<ISO-8601 UTC string>"}`.

### D. `escalation_context` Fields on `escalations`
Ensure the `escalations` table stores:
- `workspace_id`, `platform` (`'telegram' | 'instagram' | 'messenger' | 'whatsapp'`), `account_id`, `contact_id`, `suggested_draft`
So that even after a backend restart, Telegram **`Approve`** / **`Edit Reply`** callbacks can reconstruct `EscalationContext` and deliver the reply back through the exact connected Page/IG/WhatsApp/Telegram account via `OutboundSenderRegistry`.

### E. `processed_telegram_updates` (Backing `TelegramUpdateDedupStore`)

Prevents duplicate Telegram webhook processing across retries and concurrent `max_connections` deliveries (`update_id` values can jump after inactivity, so store exact integer keys — never contiguous ranges):

```sql
CREATE TABLE processed_telegram_updates (
    bot_name    VARCHAR(32) NOT NULL,  -- 'escalation' | 'business'
    update_id   BIGINT NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (bot_name, update_id)
);
CREATE INDEX ix_processed_telegram_updates_expires_at
    ON processed_telegram_updates (expires_at);
```

- Insert atomically via `ON CONFLICT DO NOTHING RETURNING 1` (`True` = new, `False` = duplicate). Clean up rows where `expires_at <= now()` periodically (or back with Redis `SET tg:upd:{bot_name}:{update_id} 1 NX EX 86400`).

### F. In-Memory Member 3 Stores to Replace Before Multi-Replica / Serverless Hosting

| Current In-Memory Default | Replace With | Purpose |
|---|---|---|
| `MemoryStorage` (Escalation Edit FSM) | Redis `RedisStorage` | Survives restarts & shared across replicas |
| `ControlCallbackRefs` (`callback_data` short ref map) | Redis / DB table | Keeps inline control buttons working after restarts |
| `InMemoryEscalationStateStore` & per-ID `asyncio.Lock` | PostgreSQL conditional `UPDATE` + Redis lock | One-time `Approve` / `Edit` / `Take Over` idempotency |
| `escalation_context` / contact locks | PostgreSQL (`escalations`) + Redis lock | Routes human replies after restart / prevents races |
| `SlidingWindowDebouncer` timers | Redis / queue-backed delayed flush | Preserves burst merging when horizontally scaled |
| `InMemoryTelegramUpdateDedupStore` | `processed_telegram_updates` / Redis `NX EX` | Deduplicates webhook retries per `(bot_name, update_id)` |

### G. User Data Deletion Cleanup Contract
When deleting a user account or handling a Meta Data Deletion Request Callback, purge/anonymize tenant rows transactionally (`ON DELETE CASCADE` on `users.id` or explicit delete by `platform` + external ID) and return `{"url": "<status_url>", "confirmation_code": "<code>"}`:
- `users`, `personas`, `accounts`, `social_connections`, `business_connections`
- `data_warehouse` messages & selected conversation rows (+ trigger Vector DB deletion for `user_id` / `persona_id`)
- `platform_auto_reply_settings`, `contact_auto_reply_settings`, `escalations`, `telegram_link_tokens`
- Scoped `processed_webhook_events` rows (and revoke upstream tokens where supported).

> *For production retention, legal compliance, and data-deletion launch checklists, see `PRODUCTION_LAUNCH_GUIDE.md`.*
