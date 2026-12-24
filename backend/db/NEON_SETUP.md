# Neon Serverless Postgres Setup Guide

This guide documents the Neon database setup for the Kifi backend (`backend/db/`).
Never commit real credentials, hostnames, or `.env` files.

---

## 1. Project & Branch Layout

- **Project name:** `kifi`
- **Region:** `aws-eu-central-1` (Frankfurt — closest AWS region to Algeria)
- **Postgres version:** `16` (matches `docker-compose.yml`)
- **Neon branches:**
  - `main`: untouched default branch (reserved for production/baseline).
  - `dev`: branched off `main`; used for active development and migration verification.
- **Roles:**
  - `kifi_owner`: database owner role, used strictly for running Alembic migrations.
  - `kifi_app`: scoped `read_write` role on database `kifi`, used for application runtime traffic.

---

## 2. Connection String Conversion for `asyncpg`

Neon's default connection string uses standard libpq parameters (`sslmode=require` and `channel_binding=require`), which `asyncpg` rejects. Convert the Neon URI before placing it in `DATABASE_URL`:

1. **Scheme:** Replace the standard Postgres scheme prefix with the SQLAlchemy asyncpg dialect (`+asyncpg`).
2. **Query parameters:** Remove `sslmode` and `channel_binding`.
3. **TLS:** Enable TLS using the `asyncpg` query parameter `ssl` set to `require`.

---

## 3. Direct vs. Pooled Endpoints

Neon exposes two endpoint hostnames per branch:

| Variant | Hostname Form | Role | When to Use |
|---|---|---|---|
| **Direct** | Standard endpoint (no `-pooler` suffix) | `kifi_owner` | Alembic migrations (`upgrade`, `check`), schema inspection, and DDL |
| **Pooled** | Endpoint containing `-pooler` | `kifi_app` | FastAPI runtime traffic (`DATABASE_URL_POOLED` / app container env) |

> **Why:** PgBouncer transaction pooling on `-pooler` endpoints can conflict with DDL locks and prepared statements during migrations, so Alembic must always use the direct endpoint.

---

## 4. Running Migrations Against Neon

1. Put the **direct** `asyncpg` URL in your local, untracked `backend/.env` as `DATABASE_URL`.
2. Run Alembic from `backend/` (or pass `-c backend/db/alembic.ini` from the repo root):

```powershell
cd backend
..\.venv\Scripts\python.exe -m alembic -c db/alembic.ini upgrade head
..\.venv\Scripts\python.exe -m alembic -c db/alembic.ini check
```

*(With `uv`: `uv run --project backend alembic -c backend/db/alembic.ini upgrade head`.)*

---

## 5. Suggested Snippet for `backend/.env.example` & Deployment Config

For Chouaib (Backend Lead) — suggested placeholders for `backend/.env.example` and deployment environment configuration (keep secrets in GitHub Secrets / deployment secret store, never in git):

```dotenv
# Runtime app connection (use Neon -pooler host with kifi_app role)
DATABASE_URL=<asyncpg-pooled-connection-uri-with-ssl-require>

# Direct connection for Alembic migrations only (use non-pooler host with kifi_owner role)
DATABASE_URL_DIRECT=<asyncpg-direct-connection-uri-with-ssl-require>
```
