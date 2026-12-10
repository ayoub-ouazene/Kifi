"""Shared pytest fixtures for the db test suite.

Provides an isolated async SQLite engine and session for every test.
SQLite foreign-key enforcement is activated via a ``PRAGMA`` issued on each
new connection so that cascade-delete behaviour can be verified without a
running PostgreSQL instance.
"""

import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models import Base

_TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


def _set_sqlite_pragma(dbapi_conn, _connection_record):
    """Enable SQLite foreign-key enforcement for every new connection.

    Args:
        dbapi_conn: The raw DBAPI connection object.
        _connection_record: Unused connection record supplied by SQLAlchemy.
    """
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@pytest_asyncio.fixture()
async def async_engine():
    """Yield a fresh async SQLite engine with an empty schema.

    Yields:
        An :class:`~sqlalchemy.ext.asyncio.AsyncEngine` with all tables
        created and ready for use.  Drops all tables on teardown.
    """
    engine = create_async_engine(_TEST_DATABASE_URL, echo=False)
    event.listen(engine.sync_engine, "connect", _set_sqlite_pragma)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture()
async def db_session(async_engine):
    """Yield an open ``AsyncSession`` bound to the test engine.

    Args:
        async_engine: The test engine fixture.

    Yields:
        An open :class:`~sqlalchemy.ext.asyncio.AsyncSession`.
    """
    factory = async_sessionmaker(async_engine, expire_on_commit=False)
    async with factory() as session:
        yield session
