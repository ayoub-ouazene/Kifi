# Kifi Frontend (`frontend/`)

Next.js 15 (App Router) + TypeScript (strict) + Tailwind CSS v4 + Framer Motion + Radix UI frontend for **Kifi** — the Algerian Darija / Arabizi / Arabic AI auto-reply & group digest platform.

- **Active platforms only:** `telegram`, `instagram`, `messenger`, `whatsapp`.
- **Single mock switch:** `NEXT_PUBLIC_USE_MOCKS=true` (default while FastAPI endpoints finish wiring).

## Quick Start (PowerShell)

```powershell
cd frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```

Open http://localhost:3000.

## Verification Commands

```powershell
npm run typecheck
npm run lint
npm run build
```

## Environment Variables (`.env.example`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_USE_MOCKS` | `true` | Toggle realistic Darija mock workspace vs. live FastAPI calls |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Base URL for FastAPI backend |
| `NEXT_PUBLIC_APP_URL` | `http://localhost:3000` | Public frontend origin |
| `NEXT_PUBLIC_TELEGRAM_BUSINESS_BOT_USERNAME` | `kifi_reply_bot` | Secretary Mode auto-reply bot handle |
| `NEXT_PUBLIC_TELEGRAM_ESCALATION_BOT_USERNAME` | `kifi_escalation_bot` | Separate owner Escalation & Control bot handle |

## Folder Map

```text
frontend/src/
├── app/
│   ├── page.tsx                       # Editorial Landing Page (burst simulator, channels, DZD pricing, FAQ)
│   ├── login/page.tsx                 # Email + Google OAuth sign-in
│   ├── signup/page.tsx                # Email + Google registration
│   ├── auth/
│   │   ├── complete/page.tsx          # OAuth callback completion (/me verification)
│   │   └── [provider]/callback/route.ts # Forwards Google OAuth callback preserving state cookies
│   ├── privacy/page.tsx               # Public Privacy Policy (pending legal review)
│   ├── terms/page.tsx                 # Public Terms of Service (pending legal review)
│   ├── data-deletion/page.tsx         # Public Data Deletion + Meta callback JSON spec
│   └── (workspace)/
│       ├── layout.tsx                 # WorkspaceProvider + responsive AppShell
│       ├── dashboard/page.tsx         # Global kill-switch, channel health, escalations, persona readiness
│       ├── personas/page.tsx          # Persona CRUD (no manual status), privacy guard, behavioral_rules, verification report
│       ├── ingestion/page.tsx         # Drag-and-drop ZIP upload, 100-msg warning, warehouse selector
│       ├── playground/page.tsx        # StreamEvent simulator (token, message_part, escalate, done)
│       ├── channels/page.tsx          # ONBOARDING_SPECS modal, IG byte cap, WA 1,000 free msg meter, MTProto warning
│       ├── controls/page.tsx          # 3-level precedence (Global → Platform → Contact), BSUID/wa_id
│       ├── escalations/page.tsx       # One-time Approve / Edit / Take Over + post-action prompt
│       ├── digests/page.tsx           # Sprint 7 group chat digests (mode="summarize")
│       ├── api-keys/page.tsx          # One-time secret creation, revoke, REST snippets
│       └── billing/page.tsx           # DZD wallet (g_balance), Chargily Pay V2 plans, ledger
├── components/
│   ├── brand-mark.tsx                 # KifiLogo + active platform marks
│   ├── legal-shell.tsx                # Shared public legal page chrome
│   ├── providers.tsx                  # MotionConfig (reducedMotion="user") + toast context
│   ├── landing/                       # Scroll-aware nav, magnetic button, burst simulator, channel tabs, FAQ
│   ├── ui/                            # Button, Badge, Switch, Dialog (Radix)
│   └── workspace/app-shell.tsx        # Sidebar, persona switcher, Emergency Pause, mobile drawer
└── lib/
    ├── utils.ts                       # cn, formatDzd, formatRelativeTime, utf8ByteLength
    ├── store.tsx                      # Client state mutations across workspace routes
    └── api/
        ├── types.ts                   # Exact mirror of backend Pydantic v2 / DB / WS schemas
        ├── onboarding.ts              # Mirror of backend/live_adapters/onboarding.py
        ├── mock-data.ts               # Authentic Algerian / Darija seed snapshot
        └── client.ts                  # apiFetch<T>(), resolveEffectiveStatus(), simulatePlaygroundStream()
```

## Design Tokens (`src/app/globals.css`)

- **Palette:** Paper `#f6f2ea`, Surface `#fffdf9`, Surface-2 `#efe9dd`, Ink `#141816`, Algiers Terracotta `#c4502a`, Sage `#1e6b52`, Brass `#9f6b17`, Crimson `#9f2930`, Obsidian `#121614`.
- **Typography:** `Bricolage Grotesque` (display), `Instrument Serif` (editorial hero emphasis), `Plus Jakarta Sans` (UI body), `IBM Plex Sans Arabic` (Arabic script bubbles), `JetBrains Mono` (protocol frames, IDs, byte counters).
- **Bidirectional safety:** Every user/Darija message bubble applies `dir="auto"` with `unicode-bidi: plaintext`.

## Backend Endpoint Contract Map (for Chouaib)

| Area | Route(s) | Status in Backend |
| :--- | :--- | :--- |
| Health | `GET /health` | Live |
| Auth & OAuth | `POST /register`, `/login`, `/logout`, `GET /me`, `/auth/google/login` | Wired in Frontend (`NEXT_PUBLIC_USE_MOCKS=false`) + Live *(Meta user SSO removed in PR #50)* |
| Personas & Rules | `POST/GET /personas`, `GET/PATCH/DELETE /personas/{id}`, `/personas/{id}/rules` | Wired in Frontend (`NEXT_PUBLIC_USE_MOCKS=false`) + Live |
| Ingestion & Warehouse | `POST /api/v1/integrations/zip/upload` & `/zip/upload-url` (via `/api/blob/zip-upload` + `zip-handoff`, `202` + `GET /jobs/{id}`), `GET /conversations`, `PATCH /conversations/selection`, `POST /rag/index` (`202` + `GET /jobs/{id}`) | Wired in Frontend (`NEXT_PUBLIC_USE_MOCKS=false`) + Live |
| Developer API | `POST /api/v1/agents/{persona_id}/generate-reply` | Wired in Frontend (`NEXT_PUBLIC_USE_MOCKS=false`) + Live |
| Onboarding Specs | `GET /api/v1/integrations/onboarding-specs` | **To wire** (mirrored in `onboarding.ts`; note Meta IG Unified Login needs alignment/verification) |
| Channels | `GET /channels`, connect/disconnect actions & Meta channel OAuth (e.g., Unified Login `config_id` flow if used, separate `redirect_uri`) | **To wire & verify** *(Workspace/Channels require auth; no Meta channel OAuth or Page/IG/WA authorization live yet. Meta Business Verification was observed incomplete and `Publish` disabled [reason not established], App Review/Advanced Access/provider verification may apply to outside-business use [unverified; students not claimed ineligible], and Meta production approvals are intentionally deferred for this student project — recorded as Meta limitations)* |
| Auto-Reply Controls | `GET /controls`, `PATCH /controls/global`, `/controls/platform/{p}`, `/controls/contact` | **To wire** (`resolve_effective_status()` mirrored in `client.ts`) |
| Escalations | `GET /escalations`, `POST /escalations/{id}/action`, `/auto-reply-decision` | **To wire** |
| Group Digests | `GET /digests`, `POST /digests/summarize` | **To wire** |
| API Key CRUD | `GET/POST /api/v1/keys`, `DELETE /api/v1/keys/{id}` | **To wire** |
| Billing / Chargily V2 | `GET /billing`, `POST /billing/topup`, `POST /webhooks/chargily` | **To wire** |
| Meta Data Deletion | `POST /webhooks/meta/data-deletion` | **To wire** (JSON shape documented on `/data-deletion`) |
