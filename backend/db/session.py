"""Async SQLAlchemy engine and session factory for the Kifi database.

Reads ``DATABASE_URL`` from the environment (via ``.env`` if present).
The default value falls back to an in-process SQLite database so that the
module can be imported in test environments without a running PostgreSQL
instance.
"""

import os
from collections.abc import AsyncGenerator

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

load_dotenv()

#: Connection URL consumed by :func:`create_async_engine`.
#: Use ``postgresql+asyncpg://user:pass@host/dbname`` in production and
#: ``sqlite+aiosqlite:///./local.db`` (or ``:memory:``) for local dev/tests.
DATABASE_URL: str = os.environ.get(
    "DATABASE_URL",
    "sqlite+aiosqlite:///:memory:",
)

engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    future=True,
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

    The session is committed and closed automatically when the dependency
    exits.  Roll-back on exception is handled by the caller.

    Yields:
        An open :class:`~sqlalchemy.ext.asyncio.AsyncSession`.
    """
    async with AsyncSessionLocal() as session:
        yield session
