"""Tests for ORM model constraints, defaults, and cascade-delete behaviour.

All tests use an in-process SQLite database (``sqlite+aiosqlite:///:memory:``)
so they run without a PostgreSQL instance.  SQLite foreign-key enforcement is
enabled per-connection via the ``PRAGMA foreign_keys = ON`` event listener
registered in :mod:`conftest`.
"""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from db.models import (
    AuthProvider,
    Persona,
    PersonaStatus,
    SourcePlatform,
    User,
    Workspace,
)
from db.session import get_session

# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------


async def test_user_created_with_uuid(db_session):
    """Creating a User auto-assigns a UUID primary key."""
    user = User(auth_provider=AuthProvider.local, email="a@example.com")
    db_session.add(user)
    await db_session.commit()

    assert isinstance(user.id, uuid.UUID)


async def test_user_defaults(db_session):
    """New users are active by default and receive timestamps."""
    user = User(auth_provider=AuthProvider.local, email="b@example.com")
    db_session.add(user)
    await db_session.commit()

    assert user.is_active is True
    assert user.created_at is not None
    assert user.updated_at is not None


async def test_user_sso_has_no_password_hash(db_session):
    """SSO users (Google / Meta) can omit password_hash."""
    user = User(
        auth_provider=AuthProvider.google,
        email="sso@example.com",
        provider_user_id="google-sub-123",
    )
    db_session.add(user)
    await db_session.commit()

    assert user.password_hash is None


async def test_user_email_unique(db_session):
    """Two users with the same email raise IntegrityError."""
    u1 = User(auth_provider=AuthProvider.local, email="dup@example.com")
    u2 = User(auth_provider=AuthProvider.local, email="dup@example.com")
    db_session.add_all([u1, u2])

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_user_null_email_allowed(db_session):
    """email may be NULL (future headless / provider-only flows)."""
    user = User(auth_provider=AuthProvider.meta)
    db_session.add(user)
    await db_session.commit()

    assert user.email is None


# ---------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------


async def test_workspace_links_to_user(db_session):
    """Workspace.owner_id must reference an existing User."""
    user = User(auth_provider=AuthProvider.local)
    db_session.add(user)
    await db_session.flush()

    ws = Workspace(owner_id=user.id, name="My Workspace")
    db_session.add(ws)
    await db_session.commit()

    assert ws.owner_id == user.id
    assert isinstance(ws.id, uuid.UUID)


async def test_workspace_name_stored(db_session):
    """Workspace name is persisted exactly as supplied."""
    user = User(auth_provider=AuthProvider.local)
    db_session.add(user)
    await db_session.flush()

    ws = Workspace(owner_id=user.id, name="كيفي")
    db_session.add(ws)
    await db_session.commit()

    fetched = await db_session.get(Workspace, ws.id)
    assert fetched is not None
    assert fetched.name == "كيفي"


# ---------------------------------------------------------------------------
# Persona
# ---------------------------------------------------------------------------


async def _make_user_and_workspace(session):
    """Create and flush a User + Workspace, return (user, workspace)."""
    user = User(auth_provider=AuthProvider.local)
    session.add(user)
    await session.flush()

    ws = Workspace(owner_id=user.id, name="WS")
    session.add(ws)
    await session.flush()

    return user, ws


async def test_persona_defaults_to_pending(db_session):
    """New personas start with status=pending."""
    _, ws = await _make_user_and_workspace(db_session)

    p = Persona(
        workspace_id=ws.id,
        name="Telegram Bot",
        source_platform=SourcePlatform.telegram,
    )
    db_session.add(p)
    await db_session.commit()

    assert p.status == PersonaStatus.pending
    assert isinstance(p.id, uuid.UUID)


async def test_persona_all_platforms(db_session):
    """Every SourcePlatform value can be persisted."""
    _, ws = await _make_user_and_workspace(db_session)

    for platform in SourcePlatform:
        p = Persona(
            workspace_id=ws.id,
            name=platform.value,
            source_platform=platform,
        )
        db_session.add(p)

    await db_session.commit()


async def test_persona_unique_name_per_workspace(db_session):
    """Two personas with the same name in the same workspace raise IntegrityError."""
    _, ws = await _make_user_and_workspace(db_session)

    p1 = Persona(
        workspace_id=ws.id, name="Bot", source_platform=SourcePlatform.instagram
    )
    p2 = Persona(
        workspace_id=ws.id, name="Bot", source_platform=SourcePlatform.facebook
    )
    db_session.add_all([p1, p2])

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_persona_same_name_different_workspaces(db_session):
    """The same persona name may appear in different workspaces."""
    user = User(auth_provider=AuthProvider.local)
    db_session.add(user)
    await db_session.flush()

    ws1 = Workspace(owner_id=user.id, name="WS1")
    ws2 = Workspace(owner_id=user.id, name="WS2")
    db_session.add_all([ws1, ws2])
    await db_session.flush()

    p1 = Persona(workspace_id=ws1.id, name="Bot", source_platform=SourcePlatform.reddit)
    p2 = Persona(workspace_id=ws2.id, name="Bot", source_platform=SourcePlatform.reddit)
    db_session.add_all([p1, p2])
    await db_session.commit()  # must not raise


# ---------------------------------------------------------------------------
# Cascade deletes
# ---------------------------------------------------------------------------


async def test_cascade_user_delete_removes_workspace_and_persona(db_session):
    """Deleting a User cascades to its Workspaces and Personas."""
    user, ws = await _make_user_and_workspace(db_session)
    ws_id = ws.id

    p = Persona(workspace_id=ws.id, name="P", source_platform=SourcePlatform.whatsapp)
    db_session.add(p)
    await db_session.commit()
    p_id = p.id

    await db_session.delete(user)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(Workspace, ws_id) is None
    assert await db_session.get(Persona, p_id) is None


async def test_cascade_workspace_delete_removes_personas(db_session):
    """Deleting a Workspace cascades to its Personas (but not the User)."""
    user, ws = await _make_user_and_workspace(db_session)
    user_id = user.id

    p = Persona(workspace_id=ws.id, name="P", source_platform=SourcePlatform.instagram)
    db_session.add(p)
    await db_session.commit()
    p_id = p.id

    await db_session.delete(ws)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(Persona, p_id) is None
    assert await db_session.get(User, user_id) is not None


# ---------------------------------------------------------------------------
# Repr helpers (smoke)
# ---------------------------------------------------------------------------


async def test_repr_strings(db_session):
    """__repr__ for each model returns a non-empty string."""
    user = User(auth_provider=AuthProvider.local, email="repr@example.com")
    db_session.add(user)
    await db_session.flush()

    ws = Workspace(owner_id=user.id, name="R")
    db_session.add(ws)
    await db_session.flush()

    p = Persona(workspace_id=ws.id, name="X", source_platform=SourcePlatform.facebook)
    db_session.add(p)
    await db_session.flush()

    assert "User" in repr(user)
    assert "Workspace" in repr(ws)
    assert "Persona" in repr(p)


async def test_get_session_yields_async_session():
    """get_session yields an open AsyncSession and closes cleanly."""
    gen = get_session()
    session = await gen.__anext__()
    assert session is not None
    await gen.aclose()
