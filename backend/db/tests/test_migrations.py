"""Tests verifying that Alembic migrations upgrade and downgrade cleanly.

Uses a temporary on-disk SQLite database so Alembic's async engine runner can
open, migrate, inspect, and tear down the schema without a PostgreSQL server.
"""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

_ALEMBIC_INI = str(Path(__file__).resolve().parent.parent / "alembic.ini")


def _make_alembic_config(db_path: Path) -> Config:
    """Build an Alembic Config pointing at *db_path* via ``DATABASE_URL``.

    Args:
        db_path: Path to the temporary SQLite file.

    Returns:
        Configured :class:`~alembic.config.Config` instance.
    """
    cfg = Config(_ALEMBIC_INI)
    # Override script_location to an absolute path so tests pass regardless
    # of the working directory pytest was invoked from.
    cfg.set_main_option(
        "script_location",
        str(Path(__file__).resolve().parent.parent / "migrations"),
    )
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    return cfg


def test_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    """Running upgrade head creates all 3 tables; downgrade base drops them."""
    db_file = tmp_path / "test_mig.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    cfg = _make_alembic_config(db_file)

    # Upgrade to head.
    command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {"users", "workspaces", "personas", "alembic_version"} <= tables

    # Downgrade back to base.
    command.downgrade(cfg, "base")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_after = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert "users" not in tables_after
    assert "workspaces" not in tables_after
    assert "personas" not in tables_after
