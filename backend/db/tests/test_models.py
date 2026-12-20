"""Tests for ORM model constraints, defaults, and cascade-delete behaviour.

All tests use an in-process SQLite database (``sqlite+aiosqlite:///:memory:``)
so they run without a PostgreSQL instance.  SQLite foreign-key enforcement is
enabled per-connection via the ``PRAGMA foreign_keys = ON`` event listener
registered in :mod:`conftest`.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, StatementError

from db.models import (
    Account,
    AuthProvider,
    Message,
    Persona,
    PersonaStatus,
    SourcePlatform,
    User,
)
from db.seed import DEMO_EMAIL, seed_sample_data
from db.session import get_session

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _make_user(session, email: str | None = None) -> User:
    """Create and flush a local User."""
    user = User(auth_provider=AuthProvider.local, email=email)
    session.add(user)
    await session.flush()
    return user


async def _make_persona(session, user: User, name: str = "My Persona") -> Persona:
    """Create and flush a Persona owned by *user*."""
    persona = Persona(user_id=user.id, name=name)
    session.add(persona)
    await session.flush()
    return persona


async def _make_account(
    session,
    persona: Persona,
    source: SourcePlatform = SourcePlatform.whatsapp,
    acc_name: str = "wa_acc",
) -> Account:
    """Create and flush an Account linked to *persona*."""
    account = Account(persona_id=persona.id, source=source, acc_name=acc_name)
    session.add(account)
    await session.flush()
    return account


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
    """New users receive wallet, premium, active defaults and timestamps."""
    user = User(auth_provider=AuthProvider.local, email="b@example.com")
    db_session.add(user)
    await db_session.commit()

    assert user.g_balance == Decimal("0.00")
    assert user.is_premium is False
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
# Persona
# ---------------------------------------------------------------------------


async def test_persona_defaults(db_session):
    """New personas start with status=pending, 0 balances, and is_active=True."""
    user = await _make_user(db_session)
    persona = Persona(user_id=user.id, name="Darija Bot", description="Personal bot")
    db_session.add(persona)
    await db_session.commit()

    assert isinstance(persona.id, uuid.UUID)
    assert persona.status == PersonaStatus.pending
    assert persona.limit_balance == Decimal("0.00")
    assert persona.consumption == Decimal("0.00")
    assert persona.api_key_hash is None
    assert persona.is_active is True


async def test_persona_unique_name_per_user(db_session):
    """Two personas with the same name under the same user raise IntegrityError."""
    user = await _make_user(db_session)
    p1 = Persona(user_id=user.id, name="Bot")
    p2 = Persona(user_id=user.id, name="Bot")
    db_session.add_all([p1, p2])

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_persona_same_name_different_users(db_session):
    """The same persona name may appear under different users."""
    u1 = await _make_user(db_session, email="u1@example.com")
    u2 = await _make_user(db_session, email="u2@example.com")

    p1 = Persona(user_id=u1.id, name="Bot")
    p2 = Persona(user_id=u2.id, name="Bot")
    db_session.add_all([p1, p2])
    await db_session.commit()


async def test_persona_unique_api_key_hash(db_session):
    """Duplicate non-null api_key_hash values raise IntegrityError."""
    u1 = await _make_user(db_session, email="k1@example.com")
    u2 = await _make_user(db_session, email="k2@example.com")
    digest = "a" * 64

    p1 = Persona(user_id=u1.id, name="Bot1", api_key_hash=digest)
    p2 = Persona(user_id=u2.id, name="Bot2", api_key_hash=digest)
    db_session.add_all([p1, p2])

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_persona_multiple_null_api_key_hashes_allowed(db_session):
    """Multiple personas without an API key (NULL api_key_hash) are allowed."""
    user = await _make_user(db_session)
    p1 = Persona(user_id=user.id, name="NoKey1")
    p2 = Persona(user_id=user.id, name="NoKey2")
    db_session.add_all([p1, p2])
    await db_session.commit()


# ---------------------------------------------------------------------------
# Account & Message
# ---------------------------------------------------------------------------


async def test_account_all_platforms(db_session):
    """Every SourcePlatform value can be persisted on Account."""
    user = await _make_user(db_session)
    persona = await _make_persona(db_session, user)

    for platform in SourcePlatform:
        acc = Account(
            persona_id=persona.id,
            source=platform,
            acc_name=f"acc_{platform.value}",
            zip_path=None,
        )
        db_session.add(acc)

    await db_session.commit()


async def test_message_autoincrement_and_defaults(db_session):
    """Messages receive sequential integer PKs and default is_selected=True."""
    user = await _make_user(db_session)
    persona = await _make_persona(db_session, user)
    account = await _make_account(db_session, persona)

    now = datetime.now(UTC)
    m1 = Message(
        acc_id=account.acc_id,
        conversation_id="conv_1",
        sender_name="Karim",
        is_from_user=False,
        message="Salam khoya",
        sent_at=now,
    )
    m2 = Message(
        acc_id=account.acc_id,
        conversation_id="conv_1",
        sender_name="Mouatez",
        is_from_user=True,
        message="Labas hamdoullah",
        sent_at=now,
        is_selected=False,
    )
    db_session.add_all([m1, m2])
    await db_session.commit()

    assert isinstance(m1.message_id, int)
    assert m2.message_id > m1.message_id
    assert m1.is_selected is True
    assert m2.is_selected is False


# ---------------------------------------------------------------------------
# Enum validation & Foreign Key enforcement
# ---------------------------------------------------------------------------


async def test_invalid_enum_rejected(db_session):
    """Invalid enum values fail validation when persisting."""
    user = await _make_user(db_session)
    persona = await _make_persona(db_session, user)

    bad_acc = Account(
        persona_id=persona.id,
        source="snapchat",  # type: ignore[arg-type]
        acc_name="bad",
    )
    db_session.add(bad_acc)

    with pytest.raises((StatementError, LookupError, IntegrityError)):
        await db_session.commit()


async def test_fk_violation_persona_without_user(db_session):
    """Inserting a Persona with a non-existent user_id raises IntegrityError."""
    orphan_persona = Persona(user_id=uuid.uuid4(), name="Orphan")
    db_session.add(orphan_persona)

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_fk_violation_account_without_persona(db_session):
    """Inserting an Account with a non-existent persona_id raises IntegrityError."""
    orphan_account = Account(
        persona_id=uuid.uuid4(),
        source=SourcePlatform.telegram,
        acc_name="ghost",
    )
    db_session.add(orphan_account)

    with pytest.raises(IntegrityError):
        await db_session.commit()


async def test_fk_violation_message_without_account(db_session):
    """Inserting a Message with a non-existent acc_id raises IntegrityError."""
    orphan_msg = Message(
        acc_id=uuid.uuid4(),
        conversation_id="c1",
        sender_name="Someone",
        is_from_user=False,
        message="hi",
        sent_at=datetime.now(UTC),
    )
    db_session.add(orphan_msg)

    with pytest.raises(IntegrityError):
        await db_session.commit()


# ---------------------------------------------------------------------------
# Cascade deletes (User -> Persona -> Account -> Message)
# ---------------------------------------------------------------------------


async def test_cascade_user_delete_removes_full_chain(db_session):
    """Deleting a User cascades to Personas, Accounts, and Messages."""
    user = await _make_user(db_session)
    persona = await _make_persona(db_session, user)
    account = await _make_account(db_session, persona)
    msg = Message(
        acc_id=account.acc_id,
        conversation_id="c1",
        sender_name="Aymen",
        is_from_user=False,
        message="Wach rak",
        sent_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    p_id = persona.id
    acc_id = account.acc_id
    msg_id = msg.message_id

    await db_session.delete(user)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(Persona, p_id) is None
    assert await db_session.get(Account, acc_id) is None
    assert await db_session.get(Message, msg_id) is None


async def test_cascade_persona_delete_preserves_user(db_session):
    """Deleting a Persona removes its Accounts and Messages, keeping the User."""
    user = await _make_user(db_session)
    persona = await _make_persona(db_session, user)
    account = await _make_account(db_session, persona)
    msg = Message(
        acc_id=account.acc_id,
        conversation_id="c1",
        sender_name="Moncef",
        is_from_user=True,
        message="Test",
        sent_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.commit()

    user_id = user.id
    acc_id = account.acc_id
    msg_id = msg.message_id

    await db_session.delete(persona)
    await db_session.commit()
    db_session.expire_all()

    assert await db_session.get(Account, acc_id) is None
    assert await db_session.get(Message, msg_id) is None
    assert await db_session.get(User, user_id) is not None


# ---------------------------------------------------------------------------
# Repr helpers & session dependency (smoke)
# ---------------------------------------------------------------------------


async def test_repr_strings(db_session):
    """__repr__ for each model returns a non-empty descriptive string."""
    user = await _make_user(db_session, email="repr@example.com")
    persona = await _make_persona(db_session, user, name="X")
    account = await _make_account(db_session, persona)
    msg = Message(
        acc_id=account.acc_id,
        conversation_id="c1",
        sender_name="X",
        is_from_user=True,
        message="hello",
        sent_at=datetime.now(UTC),
    )
    db_session.add(msg)
    await db_session.flush()

    assert "User" in repr(user)
    assert "Persona" in repr(persona)
    assert "Account" in repr(account)
    assert "Message" in repr(msg)


async def test_get_session_yields_async_session():
    """get_session yields an open AsyncSession and closes cleanly."""
    gen = get_session()
    session = await gen.__anext__()
    assert session is not None
    await gen.aclose()


async def test_seed_sample_data_is_repeatable(db_session):
    """The seed creates a linked demo graph once and skips it on reruns."""
    assert await seed_sample_data(db_session) is True
    await db_session.commit()

    assert await seed_sample_data(db_session) is False

    counts = await db_session.execute(
        select(
            func.count(User.id.distinct()),
            func.count(Persona.id.distinct()),
            func.count(Account.acc_id.distinct()),
            func.count(Message.message_id),
        )
        .select_from(User)
        .join(Persona)
        .join(Account)
        .join(Message)
        .where(User.email == DEMO_EMAIL)
    )
    assert counts.one() == (1, 1, 1, 6)
