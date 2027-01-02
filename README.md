# Kifi

Kifi is an AI platform that learns users' Algerian Darija / Arabizi / Arabic texting styles and automates replies with human-in-the-loop Telegram escalation across Telegram, Facebook Messenger, Instagram, and WhatsApp Business.

## Live Deployments (Vercel)

| Service | Production URL | Notes |
|---|---|---|
| **Frontend (`frontend/`)** | https://kifi-dz.vercel.app | Next.js 15 web app (`kifi-dz`) |
| **Backend (`backend/`)** | https://kifi-backend.vercel.app | FastAPI API ([API Docs](https://kifi-backend.vercel.app/docs), [Health](https://kifi-backend.vercel.app/health)) |

- **OAuth Redirect URI:** `https://kifi-dz.vercel.app/auth/google/callback` (Google Sign-In only; user-level Meta SSO was removed. Member 3's Meta channel OAuth client `MetaChannelOAuthClient` is implemented in `backend/live_adapters/meta_oauth.py` using a separate `META_CHANNEL_REDIRECT_URI`—**never** reuse `/webhooks/meta/*`—while FastAPI `/channels` routes, DB `SocialProvider` schema updates, and live Meta E2E verification remain pending/deferred)
- **Webhook Base URL (`PUBLIC_BASE_URL`):** `https://kifi-backend.vercel.app` (`/webhooks/meta/{messenger,instagram,whatsapp}` and `/webhooks/telegram/{escalation,business}` wired in `backend/app/routers/webhooks.py` + `backend/app/services/webhook_runtime.py`; `/health` confirms DB/Redis connectivity and Meta's Messenger `messages` `v27.0` sample succeeded only synthetically with dummy IDs/`test_message`—no Instagram event was sent, no Page/IG account is authorized, and no WhatsApp number is registered. Restricted development-mode testing by eligible app-role users requires asset/account authorization and compliance with Meta's rules, rather than treating publication as required for every real test; App Review/Advanced Access for relevant permissions, Business Verification, and provider verification may apply to outside-business use, while exact statuses/applicability and pre-publication app-role live delivery on this app remain unverified alongside Meta's dashboard banner warning.)
- **Meta Limitations & Project Scope Decision:** Meta Business Verification was observed incomplete and `Publish` was disabled (**the reason `Publish` was disabled was not established**). For this student project, the user has decided **not** to pursue Meta Business Verification, publication, or other Meta production approvals now (recorded here as current Meta limitations for future decisions; do **not** claim students are categorically ineligible).
- **Cloud ZIP Upload Storage (`BLOB_READ_WRITE_TOKEN`):** Private Vercel Blob store `kifi-zip-uploads` on `kifi-dz` (`/api/blob/zip-upload` + `/api/blob/zip-handoff` → `POST /api/v1/integrations/zip/upload-url`, up to `100 MB`, deleted immediately after download; falls back to multipart `POST /api/v1/integrations/zip/upload` on local dev or `≤ 4 MB` archives)
- **Knowledge / RAG Pipeline (`knowledge_pipeline/`):** Hosted separately from Vercel (recommended: persistent container host such as Railway/Render/Fly.io + Qdrant Cloud) due to stateful WebSocket inference (`/ws/inference`) and embedding model (`81melody/algerianDeBERTa` + PyTorch) runtime requirements.

## Backend authentication package

The package is located in [backend/auth](backend/auth) and does not initialize a web framework or HTTP server. It exposes async provider clients that can be called from application routes later.

### Supported providers

- Google OAuth 2.0 and OpenID Connect userinfo

### Setup

Use Python 3.11 or newer and [uv](https://docs.astral.sh/uv/), then sync runtime and development dependencies:

```powershell
uv sync --project backend
```

Copy the environment template and fill in provider credentials when integrating with routes:

```powershell
Copy-Item backend/.env.example backend/.env
```

Never commit `backend/.env` or provider secrets. The committed template is [backend/.env.example](backend/.env.example).

### Example usage

```python
from auth import GoogleOAuth, generate_state, verify_state

oauth = GoogleOAuth(
    client_id="...",
    client_secret="...",
    redirect_uri="https://example.com/auth/google/callback",
)
state = generate_state()
login_url = oauth.get_login_url(state)

# In the callback route, verify the saved state before exchanging the code.
if verify_state(saved_state, incoming_state):
    profile = await oauth.get_user_profile(code)
```

The tests mock Google OAuth HTTP requests with `respx`; they do not contact Google.
