# Kifi Production Launch Guide (Owner / Ops / Business)

> Independent operational checklist for **Ayoub** (project owner / ops / business). Technical FastAPI, SQL, and WebSocket wiring contracts live separately in `backend/BACKEND_ENGINEER_DOCS.md`, `backend/DB_ENGINEER_DOCS.md`, and `backend/RAG_ENGINEER_DOCS.md`.
>
> Production API / Webhook Domain: `https://kifi-backend.vercel.app` · Frontend Web App: `https://kifi-dz.vercel.app`. Never commit real tokens or secrets to Git.

---

## 1. Dev / Local → Production Behavior Changes

| Area | Local / Dev | Production | Owner |
| --- | --- | --- | --- |
| Telegram transport (`TELEGRAM_TRANSPORT`) | `polling` (CLI scripts only) | `webhook` (both bots, wired in `app/routers/webhooks.py`) | `Ayoub` |
| Webhook base URL (`PUBLIC_BASE_URL`) | `ngrok` HTTPS tunnel | `https://kifi-backend.vercel.app` | `Ayoub` |
| `TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN` | `false` | **`false`** (never delete on deploy/restart) | `Ayoub` |
| `TELEGRAM_DROP_PENDING_UPDATES` | `false` | **`false`** (avoid losing queued messages) | `Ayoub` |
| Member 3 stores (`InMemory*` vs DB) | In-memory defaults | PostgreSQL stores in `app/services/webhook_runtime.py`; Redis recommended for FSM/debouncer on serverless | `Ayoub` / `Needs Backend` |
| Large ZIP uploads (`> 4 MB`, max `100 MB`) | Direct multipart `/api/v1/integrations/zip/upload` | Private Vercel Blob (`BLOB_READ_WRITE_TOKEN` on `kifi-dz`) → `POST /api/v1/integrations/zip/upload-url` + immediate delete | `Ayoub` |
| Debug/console logging | Verbose `[STORE]` / `[INBOUND]` CLI scripts | Disable mock scripts; scrub raw DM text from logs | `Ayoub` / `Needs Backend` |
| Test credentials & billing | `WHATSAPP_TEST_*`, test roles, Chargily test keys | Live Meta System User tokens, live Chargily Pay V2 keys | `Ayoub` |
| TLS / Cookies | `COOKIE_SECURE=false`, localhost URLs | `COOKIE_SECURE=true`, strict HTTPS-only URLs | `Ayoub` / `Needs Backend` |

### Hosting Decision: Persistent Container vs. Serverless (e.g., Vercel)

- **Vercel / Serverless:** works cleanly for the **frontend** and **stateless webhook endpoints** (returning `200 OK` fast), **only if** background processing uses a durable queue or platform `waitUntil`, and all state (FSM, `callback_data` refs, escalation locks, `update_id` dedup, burst debouncer timers) is stored in **PostgreSQL / Redis**.
- **Persistent Container (Docker / Uvicorn on Railway, Fly.io, Render, VPS):** recommended for initial launch because `asyncio.create_task` background processing, `RAGWebSocketBridge` persistent WebSocket connections, and `SlidingWindowDebouncer` timers run naturally in memory across requests.
- **Note:** Even on a persistent container, run **webhook mode** in production so replicas never fight over `getUpdates` polling.

---

## 2. Product & Business Logic Rules Across Platforms

### Reddit Permanently Dropped
- [ ] Confirm zero active Reddit code remains in `app/`, `db/`, `ingestion/`, and frontend (`Ayoub` / `Needs Backend`).
- [ ] Remove Reddit from landing pages, onboarding UI, marketing copy, and roadmap promises (`Ayoub`).

### Auto-Reply Control Plane & Escalation Policy
- [ ] Enforce **manual resume by default** after **`Take Over`** or **`Stop Auto-Reply`** (never silently re-enable auto-reply on sensitive threads) (`Needs Backend`).
- [ ] Maintain **non-destructive 3-level precedence**: **Global → Platform → Contact-on-Platform**, keyed strictly by `(workspace_id, platform, contact_id)` so e.g. *Ahmed* on Instagram stays independent from *Ahmed* on Telegram (`Needs Backend`).
- [ ] When RAG emits `EscalateEvent` (low confidence) without `suggested_draft`, hide **`Approve`** automatically and present **`Edit Reply`** + **`Take Over`** only (`Needs Backend`).

### Platform Business Rules & User-Facing Requirements *(sourced from `backend/live_adapters/onboarding.py`)*

- [ ] **Telegram — Kifi Auto-Reply Bot (Secretary Mode, Recommended):**
  - Separate central bot from the Escalation Bot (`TELEGRAM_BUSINESS_BOT_TOKEN` vs. `TELEGRAM_BOT_TOKEN`).
  - Free personal Telegram account (no Telegram Premium required).
  - User connects via `Telegram → Settings → Your Account / Profile → Chat Automation` and grants **Reply to Messages** only.
  - Private 1:1 chats only; max 1 connected bot per Telegram account; 24-hour reply window; no retroactive chat history.
  - *MTProto / Telethon:* optional fallback only, with explicit disclosure of full session access and ban risk.
- [ ] **Facebook Messenger:**
  - **Facebook Pages only** (user must hold Admin / messaging task access — no personal profiles, Professional Mode profiles, or Groups).
  - Reply-only; 24-hour standard reply window; 1 private reply per post comment within 7 days.
- [ ] **Instagram:**
  - **Professional account (Business or Creator) only** (personal accounts cannot connect).
  - Mandatory mobile toggle: `Instagram App → Profile → ☰ → Settings → Messages and story replies → Message controls → Connected tools → Allow access to messages = ON`.
  - Reply-only; 24-hour window; no group DMs; 1,000-byte UTF-8 per-message cap; human escalation required by Meta (satisfied by Kifi Escalation Bot).
- [ ] **WhatsApp Business:**
  - **WhatsApp Business** number linked to a **Meta Business Portfolio** (Admin access — no personal WhatsApp).
  - **Dedicated Cloud API number** (SMS/voice OTP; delete/export existing app chat history first) **OR Coexistence mode** (WhatsApp Business app `v2.24.17+` via Embedded Signup v4/v5; Meta decides eligibility; 20 msg/s cap; phone-app replies free).
  - **BSUID compatibility (2026):** username-adopted users may omit phone `wa_id`; Kifi uses `from_user_id` / `user_id` as the stable contact identifier.
  - 24-hour customer service window (approved templates required outside 24 hours).

### Monetization & Cost Safeguards
- [ ] **WhatsApp pricing (since Oct 1, 2026):** First **1,000 service messages/month per phone number** are free; Meta charges past 1,000 and **stops delivering if no payment method is on file in Meta Billing Hub** (`Ayoub`).
- [ ] Attach a valid billing method in **Meta Billing Hub** and align Kifi plan quotas / alerts so Kifi does not absorb unbounded WhatsApp overages (`Ayoub`).
- [ ] Switch **Chargily Pay V2** from test keys / sandbox webhook to **live keys and production webhook URL** before accepting paying customers (`Ayoub` / `Needs Backend`).

---

## 3. External Console Reconfigurations & Pre-Launch Compliance Blockers

### All 5 Production Webhook URLs + OAuth Redirect URIs

| Channel | Production URL | Config / Subscription Details | Owner |
| --- | --- | --- | --- |
| Telegram Escalation Bot | `POST https://kifi-backend.vercel.app/webhooks/telegram/escalation` | `TELEGRAM_WEBHOOK_SECRET`, derived `allowed_updates` | `Ayoub` |
| Telegram Auto-Reply Bot | `POST https://kifi-backend.vercel.app/webhooks/telegram/business` | `TELEGRAM_BUSINESS_WEBHOOK_SECRET`, `BUSINESS_ALLOWED_UPDATES` | `Ayoub` |
| Facebook Messenger | `GET/POST https://kifi-backend.vercel.app/webhooks/meta/messenger` | `object == "page"`, `messages`, `messaging_handovers`, `v27.0`, **Include Values ON** | `Ayoub` |
| Instagram | `GET/POST https://kifi-backend.vercel.app/webhooks/meta/instagram` | `object == "instagram"`, `messages`, `v27.0`, **Include Values ON** | `Ayoub` |
| WhatsApp Business | `GET/POST https://kifi-backend.vercel.app/webhooks/meta/whatsapp` | `object == "whatsapp_business_account"`, `messages`, `v27.0`, **Include Values ON** | `Ayoub` |
| Google OAuth Callback | `https://kifi-dz.vercel.app/auth/google/callback` | Google Cloud Console (`GOOGLE_REDIRECT_URI`, routed by frontend to backend) | `Ayoub` |
| Meta OAuth Callback | `https://kifi-dz.vercel.app/auth/meta/callback` | Meta App Dashboard (`META_REDIRECT_URI`, routed by frontend to backend) | `Ayoub` |

### Meta App Dashboard → Settings → Basic & Review
- [ ] **Privacy Policy URL:** live HTTPS plain HTML page with no login wall or cookie blocker (`Needs Legal` / `Ayoub`).
- [ ] **Terms of Service URL:** live HTTPS page required for Live Mode (`Needs Legal` / `Ayoub`).
- [ ] **User Data Deletion:** provide either a **Data Deletion Instructions URL** (step-by-step guide) **OR** a **Data Deletion Request Callback URL** returning `{"url": "<status_url>", "confirmation_code": "<code>"}` (`Needs Legal` / `Needs Backend`).
- [ ] **App Icon**, **Category**, and production **App Domains** configured (`Ayoub`).
- [ ] **Meta Business Verification** completed (`Ayoub`).
- [ ] **App Review (Advanced Access)** submitted with clear screencasts for `pages_messaging`, `instagram_business_manage_messages`, and `whatsapp_business_messaging` *(plus `whatsapp_business_management` if subscribing to template/account fields)* (`Ayoub`).
- [ ] Switch App Mode from Test Roles → **Live Mode** *(Business apps use Access Levels instead of a Mode toggle)* (`Ayoub`).
- [ ] Register as a **Meta Tech Provider** if offering public WhatsApp Coexistence Embedded Signup to external businesses (`Ayoub`).

### Telegram `@BotFather` Production Setup
- [ ] **Kifi Auto-Reply Bot (`TELEGRAM_BUSINESS_BOT_USERNAME`):** **Secretary Mode** (formerly Business Mode) ON, `/setjoingroups` disabled, finalized Name/About/Description/Commands (`/start`, `/status`, `/help`), and public **Privacy Policy URL** added (`Ayoub`).
- [ ] **Kifi Escalation Bot (`TELEGRAM_BOT_USERNAME`):** finalized Name/About/Description/Commands and distinct bot token confirmed (`Ayoub`).

### Secret Rotation & Hygiene Checklist
- [ ] Generate fresh production `TELEGRAM_WEBHOOK_SECRET` and `TELEGRAM_BUSINESS_WEBHOOK_SECRET` (1–256 chars `[A-Za-z0-9_-]`, never reuse bot tokens) (`Ayoub`).
- [ ] Rotate any dev `META_WEBHOOK_VERIFY_TOKEN` or tokens previously shared in chats/screenshots (`Ayoub`).
- [ ] Verify `.env` stays gitignored and production secrets live strictly in the host's secret manager (`Ayoub` / `Needs Backend`).
- [ ] Confirm separate secrets per bot and per Meta product if overridden (`META_{MESSENGER,INSTAGRAM,WHATSAPP}_VERIFY_TOKEN`) (`Ayoub`).
- [ ] Confirm no dev bypass flags, demo seeders, or `WHATSAPP_TEST_*` values remain active in production (`Needs Backend`).

---

## 4. Ordered Production Cutover, Smoke Test & Rollback Runbook

### Ordered Launch Sequence
- [ ] **1.** Legal/policy URLs live over HTTPS (Privacy Policy, Terms, Data Deletion) (`Needs Legal` / `Ayoub`).
- [ ] **2.** Production PostgreSQL (Neon), private Vercel Blob (`BLOB_READ_WRITE_TOKEN` on `kifi-dz`), hosted Redis (`REDIS_URL` recommended), and secret manager values provisioned (`Ayoub`).
- [ ] **3.** Backend deployed on `https://kifi-backend.vercel.app` with `TELEGRAM_TRANSPORT=webhook`, `TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN=false`, `TELEGRAM_DROP_PENDING_UPDATES=false` (`Ayoub`).
- [ ] **4.** Configure all 3 Meta webhook URLs (`https://kifi-backend.vercel.app/webhooks/meta/{messenger,instagram,whatsapp}`) and OAuth redirect URIs (`https://kifi-dz.vercel.app/auth/{google,meta}/callback`) (`Ayoub`).
- [ ] **5.** Run `uv run python -m scripts.manage_telegram_webhooks --bot both set` once the webhook backend deployment is live (`Ayoub`).
- [ ] **6.** Run `uv run python -m scripts.manage_telegram_webhooks --bot both status` and verify non-empty `url`, `pending_update_count=0`, and `last_error_message=None` (`Ayoub`).
- [ ] **7.** Smoke test **every active channel** (1 inbound DM + 1 auto-reply + 1 escalation `Take Over` / `Approve`): Telegram Auto-Reply + Escalation, Facebook Messenger, Instagram, and WhatsApp (`Ayoub`).

### Day-1 & Ongoing Monitoring
- [ ] Telegram `getWebhookInfo`: `pending_update_count`, `last_error_date`, `last_error_message` (`Needs Backend` / `Ayoub`).
- [ ] Webhook HTTP `403` (secret/HMAC mismatch) and `5xx` error rates (`Needs Backend`).
- [ ] Meta webhook ack latency (must stay `< 5s`) (`Needs Backend`).
- [ ] 24-hour messaging window expiries (`MessagingWindowExpiredError` / `code=131047`) (`Needs Backend`).
- [ ] WhatsApp monthly service message count vs. **1,000 free messages/month/number** quota (`Ayoub`).

### Emergency Rollback & Kill-Switch
- [ ] **Instant global stop:** send `/pause_all` in the Kifi Escalation Bot (`Ayoub`).
- [ ] **Single-channel stop:** send `/pause <platform>` (e.g., `/pause whatsapp`, `/pause instagram`) (`Ayoub`).
- [ ] **Rollback deployment safely:** keep `TELEGRAM_DELETE_WEBHOOK_ON_SHUTDOWN=false` so rolling back a container does **not** wipe active webhooks (`Needs Backend`).
- [ ] **Revert to local polling (debugging only):** explicitly run `uv run python -m scripts.manage_telegram_webhooks --bot business delete` before polling, and re-run `set` once debugging ends (`Ayoub`).
