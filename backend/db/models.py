"""SQLAlchemy 2.0 ORM models for the Kifi platform.

Three core entities:
- ``User``      – application-level identity, supports SSO (no password_hash) and local auth.
- ``Workspace`` – tenant boundary owned by a single user; isolates personas.
- ``Persona``   – an AI persona trained on a user's conversation data.

Cascade deletes flow User → Workspace → Persona so a single account purge removes all
child records in one transaction.  UUID primary keys are used throughout so they can be
embedded directly as vector metadata keys (``user_id``, ``persona_id``).
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now() -> datetime:
    """Return the current UTC datetime (timezone-aware).

    Returns:
        Current UTC datetime with timezone info.
    """
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared declarative base for all Kifi ORM models."""


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class AuthProvider(str, enum.Enum):
    """Supported authentication providers.

    Attributes:
        local: Password-based local account.
        google: Google OAuth 2.0 / OpenID Connect.
        meta: Meta (Facebook) OAuth 2.0.
    """

    local = "local"
    google = "google"
    meta = "meta"


class SourcePlatform(str, enum.Enum):
    """Platforms from which conversation data can be imported.

    Attributes:
        instagram: Instagram direct-message export.
        facebook: Facebook Messenger export.
        telegram: Telegram export (result.json).
        whatsapp: WhatsApp chat export (.txt inside a ZIP).
        reddit: Reddit private-message export.
    """

    instagram = "instagram"
    facebook = "facebook"
    telegram = "telegram"
    whatsapp = "whatsapp"
    reddit = "reddit"


class PersonaStatus(str, enum.Enum):
    """Indexing lifecycle of a persona.

    Attributes:
        pending: Conversation data uploaded but not yet indexed.
        indexing: Embedding pipeline running.
        ready: Indexed and available for inference.
        failed: Indexing failed; human intervention required.
    """

    pending = "pending"
    indexing = "indexing"
    ready = "ready"
    failed = "failed"


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class User(Base):
    """Application-level identity record.

    Supports both local (password-based) and SSO (Google / Meta) authentication.
    SSO users never have a ``password_hash``; local users never have a
    ``provider_user_id``.

    Attributes:
        id: UUID primary key.
        email: Unique, indexed, nullable only for future headless flows.
        password_hash: Bcrypt hash; ``None`` for SSO users.
        auth_provider: How the account was created.
        provider_user_id: Stable ID from the OAuth provider; ``None`` for local users.
        is_active: Soft-disable flag; inactive users cannot authenticate.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        workspaces: Child workspaces owned by this user.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    email: Mapped[str | None] = mapped_column(
        String(254),
        unique=True,
        nullable=True,
    )
    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    auth_provider: Mapped[AuthProvider] = mapped_column(
        Enum(AuthProvider, name="auth_provider_enum"),
        nullable=False,
    )
    provider_user_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )

    workspaces: Mapped[list["Workspace"]] = relationship(
        "Workspace",
        back_populates="owner",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("ix_users_email", "email"),
        Index("ix_users_auth_provider", "auth_provider"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, email, and provider.
        """
        return f"<User id={self.id} email={self.email!r} provider={self.auth_provider}>"


class Workspace(Base):
    """Tenant boundary that groups personas under one owner.

    Every workspace belongs to exactly one ``User``.  Cascading the delete from
    ``User`` removes all workspaces and their nested personas automatically.

    Attributes:
        id: UUID primary key.
        owner_id: FK to ``users.id``; indexed for fast per-user queries.
        name: Human-readable workspace label (not globally unique).
        created_at: Row creation timestamp (UTC).
        owner: Parent ``User`` relationship.
        personas: Child personas belonging to this workspace.
    """

    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )

    owner: Mapped["User"] = relationship(
        "User",
        back_populates="workspaces",
    )
    personas: Mapped[list["Persona"]] = relationship(
        "Persona",
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (Index("ix_workspaces_owner_id", "owner_id"),)

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, name, and owner_id.
        """
        return f"<Workspace id={self.id} name={self.name!r} owner_id={self.owner_id}>"


class Persona(Base):
    """AI persona trained on a specific source of conversation data.

    The ``workspace_id`` and ``id`` are the keys embedded in the vector
    database metadata as ``user_id`` (via workspace owner) and ``persona_id``.

    Attributes:
        id: UUID primary key; also used as ``persona_id`` in vector metadata.
        workspace_id: FK to ``workspaces.id``; indexed.
        name: Human-readable persona label.
        source_platform: Origin platform of the training data.
        status: Current lifecycle stage of the indexing pipeline.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        workspace: Parent ``Workspace`` relationship.
    """

    __tablename__ = "personas"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    source_platform: Mapped[SourcePlatform] = mapped_column(
        Enum(SourcePlatform, name="source_platform_enum"),
        nullable=False,
    )
    status: Mapped[PersonaStatus] = mapped_column(
        Enum(PersonaStatus, name="persona_status_enum"),
        nullable=False,
        default=PersonaStatus.pending,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )

    workspace: Mapped["Workspace"] = relationship(
        "Workspace",
        back_populates="personas",
    )

    __table_args__ = (
        Index("ix_personas_workspace_id", "workspace_id"),
        Index("ix_personas_status", "status"),
        UniqueConstraint("workspace_id", "name", name="uq_personas_workspace_name"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, name, platform, and status.
        """
        return (
            f"<Persona id={self.id} name={self.name!r}"
            f" platform={self.source_platform} status={self.status}>"
        )
