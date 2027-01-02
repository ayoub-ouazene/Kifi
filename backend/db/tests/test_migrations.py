"""Tests verifying that Alembic migrations upgrade, check, and downgrade cleanly.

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
    cfg.set_main_option(
        "script_location",
        str(Path(__file__).resolve().parent.parent / "migrations"),
    )
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ["DATABASE_MIGRATION_URL"] = f"sqlite+aiosqlite:///{db_path}"
    return cfg


def test_migration_upgrade_check_and_downgrade(tmp_path, monkeypatch):
    """Upgrade to head, check zero drift, downgrade -1, re-upgrade, downgrade base."""
    db_file = tmp_path / "test_mig.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("DATABASE_MIGRATION_URL", f"sqlite+aiosqlite:///{db_file}")

    cfg = _make_alembic_config(db_file)

    # 1. Upgrade through all revisions to head.
    command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_head = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {
        "users",
        "personas",
        "persona_privacy_settings",
        "behavioral_rules",
        "indexing_jobs",
        "accounts",
        "data_warehouse",
        "social_connections",
        "telegram_link_tokens",
        "escalations",
        "platform_auto_reply_settings",
        "contact_auto_reply_settings",
        "business_connections",
        "processed_webhook_events",
        "processed_telegram_updates",
        "alembic_version",
    } <= tables_head
    assert "workspaces" not in tables_head
    assert "messages" not in tables_head

    # 2. Verify Alembic detects zero schema drift against Base.metadata.
    command.check(cfg)

    # 3. Downgrade one revision (drops persona_privacy_settings, keeps indexing_jobs).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev7 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert "persona_privacy_settings" not in tables_rev7
    assert "indexing_jobs" in tables_rev7

    # 4. Downgrade one more revision (drops indexing_jobs, keeps behavioral_rules).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev6 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert "indexing_jobs" not in tables_rev6
    assert {
        "users",
        "personas",
        "behavioral_rules",
        "accounts",
        "data_warehouse",
        "social_connections",
        "escalations",
        "business_connections",
    } <= tables_rev6

    # 4. Downgrade one more revision (drops behavioral_rules, keeps bot tables).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev5 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {
        "users",
        "personas",
        "accounts",
        "data_warehouse",
        "social_connections",
        "escalations",
        "business_connections",
    } <= tables_rev5
    assert "behavioral_rules" not in tables_rev5

    # 5. Downgrade one more revision (drops bot/adapter/dedup tables,
    #    keeps social_connections).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev4 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {
        "users",
        "personas",
        "accounts",
        "data_warehouse",
        "social_connections",
    } <= tables_rev4
    assert "escalations" not in tables_rev4
    assert "business_connections" not in tables_rev4
    assert "processed_telegram_updates" not in tables_rev4

    # 6. Downgrade one more revision (drops social_connections, keeps data_warehouse).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev3 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {"users", "personas", "accounts", "data_warehouse"} <= tables_rev3
    assert "social_connections" not in tables_rev3

    # 7. Downgrade one more revision (restores messages table name).
    command.downgrade(cfg, "-1")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_rev2 = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    assert {"users", "personas", "accounts", "messages"} <= tables_rev2
    assert "data_warehouse" not in tables_rev2

    # 8. Re-upgrade to head, then downgrade all the way to base.
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    tables_base = set(inspect(sync_engine).get_table_names())
    sync_engine.dispose()

    for table in (
        "users",
        "workspaces",
        "personas",
        "persona_privacy_settings",
        "behavioral_rules",
        "indexing_jobs",
        "accounts",
        "messages",
        "data_warehouse",
        "social_connections",
    ):
        assert table not in tables_base
