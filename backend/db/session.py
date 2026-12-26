"""Async SQLAlchemy engine and session factory for the Kifi database.

Reads ``DATABASE_POOLING_URL`` (falling back to ``DATABASE_URL`` for local
dev/tests) from the environment (via ``.env`` if present). Automatically sets
``statement_cache_size=0`` for Neon/PgBouncer pooled ``asyncpg`` URLs.
"""

import os
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_BACKEND_ENV = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV)
load_dotenv()

#: Connection URL consumed by :func:`create_async_engine`.
#: Uses ``DATABASE_POOLING_URL`` (Neon ``-pooler`` host) first, falling back to
#: ``DATABASE_URL``, then in-memory SQLite for test imports without a DB server.
DATABASE_URL: str = (
    os.environ.get("DATABASE_POOLING_URL")
    or os.environ.get("DATABASE_URL")
    or "sqlite+aiosqlite:///:memory:"
)

_connect_args: dict[str, Any] = {}
if DATABASE_URL.startswith("postgresql+asyncpg://") and "-pooler" in DATABASE_URL:
    _connect_args["statement_cache_size"] = 0

engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    future=True,
    connect_args=_connect_args,
)

#: Pre-configured session factory.  Call ``async with AsyncSessionLocal() as
#: session:`` or use :func:`get_session` as a FastAPI dependency.
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an open ``AsyncSession`` for use as a FastAPI dependency.

    Yields:
        An open :class:`~sqlalchemy.ext.asyncio.AsyncSession`.
    """
    async with AsyncSessionLocal() as session:
        yield session
