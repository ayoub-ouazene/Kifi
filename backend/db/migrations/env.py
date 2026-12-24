"""Alembic environment configuration for the Kifi database.

Supports both *offline* (SQL script generation) and *online* (async engine)
migration modes.  The database URL is read exclusively from
``DATABASE_MIGRATION_URL`` (falling back to ``DATABASE_URL`` for backward
compatibility with local test runs) so credentials are never stored in
``alembic.ini``.

Usage (from the repo root or ``backend/`` directory)::

    alembic -c backend/db/alembic.ini upgrade head
    alembic -c backend/db/alembic.ini downgrade base
"""

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# ---------------------------------------------------------------------------
# Make "from db.models import Base" importable when alembic is invoked from
# any working directory.  We add the directory that *contains* the db/
# package (i.e. backend/) to sys.path.
# ---------------------------------------------------------------------------
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))
load_dotenv(_BACKEND_DIR / ".env")

from db.models import Base

# ---------------------------------------------------------------------------
# Alembic Config object – gives access to alembic.ini values.
# ---------------------------------------------------------------------------
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_url() -> str:
    """Return the migration database URL from the environment.

    Prefers ``DATABASE_MIGRATION_URL`` (direct/unpooled Neon URL), falling back
    to ``DATABASE_URL`` for local/test runs.

    Returns:
        The resolved migration URL, or empty string if unset.
    """
    return (
        os.environ.get("DATABASE_MIGRATION_URL")
        or os.environ.get("DATABASE_URL")
        or config.get_main_option("sqlalchemy.url", "")
    )


# ---------------------------------------------------------------------------
# Offline mode — generate a SQL script without connecting to the database.
# ---------------------------------------------------------------------------


def run_migrations_offline() -> None:
    """Run migrations in offline mode (no live DB connection).

    Generates a SQL script that can be reviewed and applied manually.
    """
    url = _get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


# ---------------------------------------------------------------------------
# Online mode — connect to the database and run migrations.
# ---------------------------------------------------------------------------


def _do_run_migrations(connection: Connection) -> None:
    """Execute pending migrations on an open synchronous connection.

    Args:
        connection: A live synchronous SQLAlchemy connection supplied by the
            async runner via ``Connection.run_sync``.
    """
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    """Create an async engine and delegate migration execution to the sync runner."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(_do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations against a live database using an async engine."""
    asyncio.run(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
