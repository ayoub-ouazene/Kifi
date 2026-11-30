# Kifi Backend Integrations & Auth

This directory contains standalone, framework-agnostic integration packages:

- `auth/`: OAuth 2.0 business logic for Google and Meta (Facebook). See [auth/README.md](auth/README.md) for backend routing and database integration details.
- `integrations/`: Async Telegram MTProto (`telethon`) and Reddit OAuth2 (`httpx`) services. See [integrations/README.md](integrations/README.md) for FastAPI route flows, RAG pipeline mapping, and DB credential storage rules.

## Directory Layout

```text
backend/
├── auth/                  # Google & Meta OAuth 2.0 clients
├── integrations/          # Telegram MTProto & Reddit OAuth2 services
├── scripts/               # Standalone interactive CLI verification scripts
└── tests/
    ├── test_security.py   # Internal CSRF state helper unit tests
    └── third_party/       # Mocked unit tests for Google, Meta, Reddit, and Telegram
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

To interactively test Google or Meta OAuth login (opens the browser and captures the local callback) or Telegram/Reddit flows after filling in `backend/.env`:

```powershell
uv run python -m scripts.verify_oauth google
uv run python -m scripts.verify_oauth meta
uv run python -m scripts.verify_integrations telegram
uv run python -m scripts.verify_integrations reddit
```

## Lint & Docstrings

Run from `backend/`:

```powershell
uv run ruff check auth integrations scripts tests
uv run pydocstyle --convention=google auth integrations scripts
```

The OAuth provider clients are async and use `httpx.AsyncClient`; Telegram uses `telethon` with `StringSession`.
