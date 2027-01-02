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
| Test credentials & billing | `WHATSAPP_TEST_*`, test roles, Chargily test keys | Live Meta channel tokens (deferred — Meta production approvals not pursued now), live Chargily Pay V2 keys | `Ayoub` |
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
  - **Auth / API drift note (observed 2027-01-02):** Meta's *API Instagram* setup stated standalone *Instagram Login* setup is unavailable for new apps and uses **Unified Login** (`Facebook Login for Business`) instead; in this app's setup UI, Unified Login showed a non-expiring Business Integration System User token as a default (do not generalize that default into a universal requirement). Member 3's `backend/live_adapters/` now supports `"unified_login"`, `"facebook_page"`, and standalone `"instagram_login"` in `MetaChannelOAuthClient` / `MetaGraphSender`; FastAPI channel HTTP routes (`Chouaib`), DB `SocialProvider` extensions (`Mouatez`), and live end-to-end verification in Meta remain pending/deferred.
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

### Meta Setup Status, Limitations & Documented Decisions (2027-01-02 Audit)

This section separates **project decisions**, **direct observations**, **current Meta documentation**, **unverified third-party/ChatGPT guidance**, and **open unknowns**—do not collapse these categories together.

> **Project Decision Recorded for Future Decisions (Student Project — 2027-01-02):**
> The user has decided **not** to pursue Meta Business Verification, Meta app publication (`Publish`), or other Meta production approvals (such as App Review, Advanced Access, or provider verification) for this student project now. These external production gates are recorded below as **current Meta platform limitations** on Meta channels (`Messenger`, `Instagram`, `WhatsApp Business`) so future contributors and project decisions account for why Meta production rollout is deferred. *(Do **not** interpret this decision as claiming students are categorically ineligible for Meta verification—student eligibility and alternatives remain unverified.)*

#### A. Observed App & Endpoint State (Not End-to-End Tested)
* **Messenger:** Callback verified (`https://kifi-backend.vercel.app/webhooks/meta/messenger`); `messages` and `messaging_handovers` subscribed at `v27.0`. On follow-up, Meta Messenger API settings sent its `messages` (`v27.0`) dashboard sample payload and showed a green success toast; **this was a synthetic field test with dummy IDs and `test_message`, not a real Page message or end-to-end delivery proof.** **No Facebook Page is associated or authorized yet.**
* **Instagram (Facebook Login / App-level webhook):** Callback configured (`https://kifi-backend.vercel.app/webhooks/meta/instagram`) with app-level `messages` subscription; `instagram_basic`, `instagram_manage_messages`, and `pages_manage_metadata` marked ready for test. **No Instagram event (synthetic or live) was sent, and no Page or Instagram account is associated or authorized yet.**
* **Instagram Unified Login (Fresh Meta Observation):** Meta's *API Instagram* setup states standalone **Instagram Login** setup is unavailable for new applications and uses **Unified Login** instead. No compatible configuration was found in Kifi; in **this app's** setup UI, Unified Login prompts for **Facebook Login for Business** with Instagram assets and showed a **non-expiring Business Integration System User token** as a default (do not assume this is a universal token requirement without verification), alongside a required Instagram account, an optional ad account, and broad proposed permissions (ads, profile, messages, comments, publishing). **No Unified Login configuration or account authorization was completed, and token/endpoint options remain unverified.**
* **WhatsApp:** Callback showed a green check (`https://kifi-backend.vercel.app/webhooks/meta/whatsapp`) and `messages` subscribed; **no phone number is registered yet.**
* **Live Runtime & Publication State:** `GET https://kifi-backend.vercel.app/health` returned `200` (`status`, `database`, and `redis` OK). The public landing page (`https://kifi-dz.vercel.app`) loaded; **Workspace** and **Channels** require sign-in. **No user login, live Page/IG/WhatsApp DM, or end-to-end auto-reply has been sent** (`/health` and Meta's synthetic `test_message` toast do **not** validate real end-to-end delivery). At last inspection, **Business Verification was incomplete (`unverified`)** and **`Publish` was disabled—the exact reason `Publish` was disabled was not established.** Meta's dashboard banner warned that applications only receive dashboard test webhooks (and no production data, including admins, developers, or testers) unless published. Distinguishing restricted development-mode testing by eligible app-role users (subject to Meta's rules and asset authorization) from outside-user production access, neither path has been live-tested on this app.

#### B. Meta Limitations & Compliance Categories: Observed Facts vs. Meta Docs vs. ChatGPT Guidance

| Category | Current Meta Docs / Observed Platform Behavior | ChatGPT-Derived SaaS Guidance *(unverified for Kifi)* | Unresolved / Project Decision |
| :--- | :--- | :--- | :--- |
| **Business Verification** | Verifies legal/business identity in Meta Business settings (official registration/supporting documents; separate from *Meta Verified*). May apply to outside-business / multi-tenant API access. | Described as required to identify the business operating a multi-user SaaS and for applicable Advanced Access permissions. | **Observed incomplete.** Do **not** assume students are categorically ineligible; student/team eligibility and alternatives remain **unverified**. **Decision:** not pursued for this student project now (recorded as a Meta limitation). |
| **App Review & Advanced Access** | Apps start in **Standard Access** (app-role accounts/developer assets only). **App Review** and **Advanced Access** for relevant permissions may apply when accessing assets or users outside the business/app roles. | Described as needed so external multi-user SaaS customers outside app roles can grant messaging permissions (`pages_messaging`, `instagram_manage_messages`, `whatsapp_business_messaging`). | Exact statuses, required scopes under Unified Login, and outside-business applicability to Kifi remain **unverified**. **Decision:** not pursued for this student project now (recorded as a Meta limitation). |
| **Provider Verification (Tech Provider / Retired Standalone Access Verification)** | Meta retired the standalone *Access Verification* form in App Dashboard, routing vetting through Business Verification + App Review; **provider verification** requirements (e.g., for serving outside businesses / Tech Provider onboarding) may still apply depending on product path. | Described as checking Tech Provider status separately from Business Verification/App Review *(reflects older Meta naming or WhatsApp onboarding tracks)*. | Exact provider-verification status and applicability for outside-business use (including WhatsApp Coexistence Embedded Signup) remain **unverified**. **Decision:** not pursued for this student project now (recorded as a Meta limitation). |
| **Publication (`Publish` / Live Mode)** | Publication governs general/outside-user production access. Restricted development-mode testing by eligible app-role users (Admins, Developers, Testers) is subject to Meta's product rules, asset/account authorization, and permissions—**publication is not implied to be required for every real test**—though **this app's** dashboard webhook banner warned that applications only receive dashboard test webhooks and no production data (including admins, developers, or testers) until published. | Publication enables production / outside-user mode once prerequisites pass. | **Observed `Publish` disabled; the reason `Publish` was disabled was NOT established.** Pre-publication app-role DM delivery on this app also remains **unverified**. **Decision:** not pursued for this student project now (recorded as a Meta limitation). |

#### C. Documented Architecture & OAuth Decision Update
* **Channel OAuth Redirect vs. Webhook Callback (Strict Rule):** PR #50 removed user sign-in SSO (`/auth/meta/login`, `/auth/meta/callback`), keeping user login strictly on Google OAuth + Email/Password. **Channel connection OAuth** (e.g., Unified Login / Facebook Login for Business) is **not** handled by webhook endpoints—**never enter `/webhooks/meta/*` as a Meta OAuth Redirect URI**.
* **Current Support Status:** Member 3's integration primitives (`MetaChannelOAuthClient` in `backend/live_adapters/meta_oauth.py` for Page/Instagram Unified Login/IG Login/WhatsApp OAuth + asset discovery + `subscribed_apps`, `verify_and_parse_meta_signed_request` + `build_meta_data_deletion_response` in `meta.py`, and `"unified_login"` routing in `MetaGraphSender`/`DbAccountResolver`) are implemented and unit-tested with mocked HTTP responses. FastAPI HTTP endpoints (`Chouaib`: `/channels/meta/*`, `/webhooks/meta/data-deletion`, `/onboarding-specs`), DB schema additions (`Mouatez`: `SocialProvider` + `meta_auth_mode`), and live Meta E2E verification remain pending/deferred.

### Meta App Dashboard → Settings → Basic & Future Production Limitations
- [ ] **Privacy Policy URL:** live HTTPS plain HTML page (`https://kifi-dz.vercel.app/privacy`, pending final legal review).
- [ ] **Terms of Service URL:** live HTTPS page (`https://kifi-dz.vercel.app/terms`, pending final legal review).
- [ ] **User Data Deletion:** provide either a **Data Deletion Instructions URL** (`https://kifi-dz.vercel.app/data-deletion`) **OR** have Backend (`Chouaib`) expose `POST /webhooks/meta/data-deletion` calling `verify_and_parse_meta_signed_request` + `build_meta_data_deletion_response` (`Needs Legal` / `Chouaib`).
- [ ] **App Icon**, **Category**, and **App Domains** (`kifi-dz.vercel.app`, `kifi-backend.vercel.app`) verified (`Ayoub`).
- [ ] *(Optional internal/app-role dev test only)* **Authorize test Page / Instagram account / test WhatsApp number**, use env token overrides or have Backend (`Chouaib`) + DB (`Mouatez`) wire `MetaChannelOAuthClient` & `MetaChannelConnectionStore` into `/channels` + `db/models.py` (`Chouaib` / `Mouatez`).
- [-] **DEFERRED (Student Project Decision — Current Meta Limitations):** Pursuing **Meta Business Verification** (observed incomplete; students not claimed categorically ineligible), **App Review / Advanced Access** for relevant permissions, **provider verification** for outside-business use, and **App Publication (`Publish`)** (observed disabled; reason not established). Recorded for future project/launch decisions only.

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
- [ ] **4.** Configure all 3 Meta webhook URLs (`https://kifi-backend.vercel.app/webhooks/meta/{messenger,instagram,whatsapp}`) and Google OAuth redirect URI (`https://kifi-dz.vercel.app/auth/google/callback`) (`Ayoub`).
- [ ] **5.** Run `uv run python -m scripts.manage_telegram_webhooks --bot both set` once the webhook backend deployment is live (`Ayoub`).
- [ ] **6.** Run `uv run python -m scripts.manage_telegram_webhooks --bot both status` and verify non-empty `url`, `pending_update_count=0`, and `last_error_message=None` (`Ayoub`).
- [ ] **7.** Smoke test **available active channels** (1 inbound DM + 1 auto-reply + 1 escalation `Take Over` / `Approve`): Telegram Auto-Reply + Escalation *(Meta channels—Messenger, Instagram, WhatsApp—remain gated/untested live under the current student-project decision not to pursue Meta Business Verification, publication, or production approvals)* (`Ayoub`).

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
