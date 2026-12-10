"""Tests for ORM model constraints, defaults, and cascade-delete behaviour.

All tests use an in-process SQLite database (``sqlite+aiosqlite:///:memory:``)
so they run without a PostgreSQL instance.  SQLite foreign-key enforcement is
enabled per-connection via the ``PRAGMA foreign_keys = ON`` event listener
registered in :mod:`conftest`.
"""
