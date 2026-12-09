# Database Engineer Integration Guide (Mouatez)

> Living reference for PostgreSQL / SQLAlchemy models, account linking, credential storage, and data sovereignty across `auth/` and `integrations/`. Keep appending new schema revisions here as sprints progress.

---

## Core Data Boundary: What PostgreSQL Stores vs. Does NOT Store

- **PostgreSQL DOES store:**
  1. Application users and OAuth SSO identities (`users`, `oauth_accounts`) from `backend/auth/`.
  2. Persistent connected-platform credentials and sync state (`social_connections`) from `backend/integrations/` (encrypted at rest).
  3. Conversation whitelisting selections (`contact_whitelist`) referencing external `chat_id` / `thread_id` identifiers.
- **PostgreSQL DOES NOT store:**
  - **Raw chat messages, Telegram history, or Reddit PM bodies.** Those flow transiently from `backend/integrations/` directly into the **RAG pipeline** (`knowledge_pipeline` -> Qdrant/Milvus).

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

### Recommended `users` & `oauth_accounts` Schema

```sql
CREATE TABLE users (
    id              BIGSERIAL PRIMARY KEY,
    email           TEXT,
    display_name    TEXT,
    avatar_url      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE oauth_accounts (
    id                BIGSERIAL PRIMARY KEY,
    user_id           BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider          TEXT NOT NULL CHECK (provider IN ('google', 'meta')),
    provider_user_id  TEXT NOT NULL,
    email             TEXT,
    display_name      TEXT,
    avatar_url        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (provider, provider_user_id)
);

CREATE INDEX users_email_idx ON users (lower(email)) WHERE email IS NOT NULL;
CREATE INDEX oauth_accounts_user_id_idx ON oauth_accounts (user_id);
```

### Account-Linking Upsert Algorithm (Single Transaction)

1. Normalize `provider` and preserve `provider_user_id` exactly as returned.
2. Lock/lookup `oauth_accounts` by `(provider, provider_user_id)` (`SELECT user_id FROM oauth_accounts WHERE provider = $1 AND provider_user_id = $2 FOR UPDATE`).
3. If found: load `users` row, update allowed profile fields + `updated_at`, return `user_id`.
4. If not found and `email` is present (and verified per provider policy): lookup `users` by `lower(email)`; if one matches, link a new `oauth_accounts` row (require confirmation/existing auth if account-takeover risk applies).
5. If Meta omits `email`: **never** match by email—create/resolve strictly by `(provider, provider_user_id)`.
6. If still not found: create `users` + `oauth_accounts` rows.
7. Handle unique-constraint race conditions by retrying the lookup. Never store client secrets, authorization codes, or raw SSO tokens in `oauth_accounts`.

---

## 2. Connected Social Accounts & Whitelisting (`backend/integrations/`)

Unlike Google/Meta login, Telegram (`StringSession`) and Reddit (`access_token` + `refresh_token`) are **data-source and egress integrations** that require persistent encrypted credentials. Keep them in a separate `social_connections` table rather than mixing them into `oauth_accounts`.

### Exact Outputs from `backend/integrations/` Needed by DB

- **Telegram (`verify_telegram_code` / `verify_telegram_2fa`):**
  - `session_string: str` (Telethon `StringSession`)
  - `user_info`: `{"id": int, "username": str | None, "first_name": str | None, "last_name": str | None, "phone": str | None}`
- **Telegram (`list_telegram_dialogs`):**
  - `[{"chat_id": int, "name": str, "is_group": bool, "is_user": bool, "unread_count": int}]`
- **Reddit (`exchange_reddit_code` / `refresh_reddit_token` & `get_reddit_user_profile`):**
  - Tokens: `{"access_token": str, "refresh_token": str | None, "expires_in": int, "scope": str}`
  - Profile: `{"id": str, "name": str}`

### Recommended `social_connections` Schema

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

### Schema Alignment Notes

1. **`contact_whitelist.external_chat_id`:**
   - Telegram group/supergroup `chat_id` values are negative 64-bit integers (e.g., `-1001234567890`), and Reddit uses string usernames or `thread_id` values like `"t4_abc123"`. Store `external_chat_id` as **`TEXT`** so all platforms fit uniformly.
2. **Encryption at rest & session revocation:**
   - Encrypt `session_string`, `access_token`, and `refresh_token` via KMS/Fernet before persisting; never store or log plaintext tokens.
   - When a user disconnects an integration (or `TelegramAuthError` indicates the session was terminated from **Telegram → Settings → Devices**), mark `status = 'revoked'` / `'expired'` and clear the encrypted credential fields.
3. **Data Sovereignty / Account Purge (`ON DELETE CASCADE`):**
   - Deleting a user row must cascade-delete all `oauth_accounts`, `social_connections`, and `contact_whitelist` rows in one transaction alongside vector deletions.
