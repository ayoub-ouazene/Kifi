# Kifi Backend Integrations & Auth

This directory contains standalone, framework-agnostic integration packages:

- `auth/`: OAuth 2.0 business logic for Google and Meta (Facebook).
- `integrations/`: Async Telegram MTProto (`telethon`) service. *(Reddit has been permanently removed from Kifi; `integrations/reddit.py` remains temporarily until backend `app/` routes are removed.)*
- `live_adapters/`: Live incoming/outbound connectors for Telegram Business Bot (primary), optional Telegram MTProto, Instagram, and Facebook Messenger.
- `telegram_bot/`: Bidirectional Telegram Escalation Bot & 3-level auto-reply control commands (`aiogram` v3).
- `rag_bridge/`: Async multiplexed WebSocket bridge (`websockets`) between FastAPI and the RAG inference server.

## Teammate Integration Docs

- **Backend Engineer (Chouaib):** [BACKEND_ENGINEER_DOCS.md](BACKEND_ENGINEER_DOCS.md)
- **Database Engineer (Mouatez):** [DB_ENGINEER_DOCS.md](DB_ENGINEER_DOCS.md)
- **RAG Engineer (Moncef):** [RAG_ENGINEER_DOCS.md](RAG_ENGINEER_DOCS.md)

## Directory Layout

```text
backend/
├── BACKEND_ENGINEER_DOCS.md  # FastAPI routes, lifespan, and error mapping
├── DB_ENGINEER_DOCS.md       # PostgreSQL schemas & credential encryption rules
├── RAG_ENGINEER_DOCS.md      # Pipeline adapters & /ws/inference server contract
├── auth/                     # Google & Meta OAuth 2.0 clients
├── integrations/             # Telegram MTProto service (reddit.py pending app/ cleanup)
├── live_adapters/            # Live connectors (TG Business Bot, MTProto, IG, Messenger)
├── telegram_bot/             # Escalation & 3-level auto-reply control bot
├── rag_bridge/               # Async WebSocket bridge to the RAG inference server
├── scripts/                  # Standalone interactive CLI verification scripts
└── tests/
    ├── test_app_agents.py             # Developer generate-reply endpoint + mock RAG tests
    ├── test_live_adapters.py          # Live adapters, Business Bot, Meta & onboarding tests
    ├── test_rag_bridge.py             # Mock RAG WebSocket server + multiplexing tests
    ├── test_security.py               # Internal CSRF state helper unit tests
    ├── test_telegram_bot.py           # Escalation bot lifecycle & FSM tests
    ├── test_telegram_bot_controls.py  # 3-level auto-reply control tests
    ├── test_telegram_to_rag_pipeline.py # End-to-end Telegram extraction -> RAG WS test
    └── third_party/                   # Mocked unit tests for Google, Meta, and Telegram
```

## Install

Use Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Run from `backend/`:

```powershell
uv sync
```

## Test

Run from `backend/`:

```powershell
uv run pytest -q
```

Or from the repository root:

```powershell
uv run --project backend pytest -q backend/tests
```

To interactively test Google or Meta OAuth login, Telegram MTProto, the Escalation Bot, or live adapters after filling in `backend/.env`:

```powershell
uv run python -m scripts.verify_oauth google
uv run python -m scripts.verify_oauth meta
uv run python -m scripts.verify_integrations telegram
uv run python -m scripts.verify_integrations telegram --session "<YOUR_STRING_SESSION>"
uv run python -m scripts.verify_telegram_bot
uv run python -m scripts.verify_live_adapters
uv run python -m scripts.verify_rag_bridge server
uv run python -m scripts.verify_rag_bridge client
```

## Lint & Docstrings

Run from `backend/`:

```powershell
uv run ruff check auth integrations rag_bridge scripts tests
uv run pydocstyle --convention=google auth integrations rag_bridge scripts
```

The OAuth provider clients are async and use `httpx.AsyncClient`; Telegram uses `telethon` with `StringSession`.
