"""SQLAlchemy 2.0 ORM models for the Kifi platform.

Four core entities forming a strict tenant hierarchy:
- ``User``    – application-level identity, supports SSO (no password_hash),
                local auth, and prepaid DZD wallet balance.
- ``Persona`` – an AI persona owned directly by a ``User``.
- ``Account`` – a connected source account (IG, FB, Telegram, WhatsApp, Reddit)
                belonging to a ``Persona``.
- ``Message`` – an individual extracted message belonging to an ``Account``.

Cascade deletes flow User → Persona → Account → Message so a single account
purge removes all child records in one transaction.  UUID primary keys are
used for ``User``, ``Persona``, and ``Account`` so IDs can be embedded directly
as vector metadata keys (``user_id``, ``persona_id``).
"""

import enum
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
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
        telegram: Telegram export (result.json or MTProto).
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


class IndexingJobStatus(str, enum.Enum):
    """Lifecycle state of an asynchronous ingestion or indexing job.

    Attributes:
        pending: Job is queued and waiting for a worker.
        indexing: Worker is extracting, cleaning, or vector-indexing data.
        ready: Job completed successfully.
        failed: Job terminated with an error.
    """

    pending = "pending"
    indexing = "indexing"
    ready = "ready"
    failed = "failed"


class IndexingJobType(str, enum.Enum):
    """Kinds of asynchronous indexing work managed by the worker queue.

    Attributes:
        ingest_telegram: Extract Telegram dialogs into ``data_warehouse``.
        ingest_reddit: Extract Reddit PM threads into ``data_warehouse``.
        ingest_zip: Parse and store an uploaded social export archive.
        index_rag: Send selected conversations to the vector indexing pipeline.
    """

    ingest_telegram = "ingest_telegram"
    ingest_reddit = "ingest_reddit"
    ingest_zip = "ingest_zip"
    index_rag = "index_rag"


class SocialProvider(str, enum.Enum):
    """Connected social messaging platforms with persistent credentials.

    Attributes:
        telegram: Telegram MTProto StringSession connection.
        reddit: Reddit OAuth2 connection.
    """

    telegram = "telegram"
    reddit = "reddit"


class SocialConnectionStatus(str, enum.Enum):
    """Lifecycle status of a persisted social connection.

    Attributes:
        active: Credentials are active and usable.
        expired: Credentials expired and need re-authentication.
        revoked: User disconnected or revoked access.
    """

    active = "active"
    expired = "expired"
    revoked = "revoked"


class BehavioralRuleType(str, enum.Enum):
    """Kinds of configurable behavioral rules attached to a persona.

    Attributes:
        negative_constraint: A prohibition/negative prompt constraint that the
            persona must never violate.
        hardcoded_rule: A fixed prompt rule injected into the persona's style
            conditioning instructions.
    """

    negative_constraint = "negative_constraint"
    hardcoded_rule = "hardcoded_rule"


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
        password_hash: Password hash; ``None`` for SSO users.
        auth_provider: How the account was created.
        provider_user_id: Stable ID from the OAuth provider; ``None`` for local users.
        g_balance: Prepaid DZD wallet balance.
        is_premium: Whether the user holds an active premium subscription.
        is_active: Soft-disable flag; inactive users cannot authenticate.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        personas: Child personas owned by this user.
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
        Enum(AuthProvider, name="auth_provider_enum", validate_strings=True),
        nullable=False,
    )
    provider_user_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    g_balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    is_premium: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    telegram_chat_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=True,
    )
    telegram_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    global_auto_reply_paused: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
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

    personas: Mapped[list["Persona"]] = relationship(
        "Persona",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    social_connections: Mapped[list["SocialConnection"]] = relationship(
        "SocialConnection",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("ix_users_email", "email"),
        Index("ix_users_auth_provider", "auth_provider"),
        Index("ix_users_telegram_chat_id", "telegram_chat_id", unique=True),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, email, and provider.
        """
        return f"<User id={self.id} email={self.email!r} provider={self.auth_provider}>"


class Persona(Base):
    """AI persona owned directly by a user.

    The ``user_id`` and ``id`` serve as the tenant keys embedded in the vector
    database metadata (``user_id``, ``persona_id``).

    Attributes:
        id: UUID primary key; also used as ``persona_id`` in vector metadata.
        user_id: FK to ``users.id``; indexed.
        name: Human-readable persona label (unique per user).
        description: Optional free-text description of the persona.
        status: Current lifecycle stage of the indexing pipeline.
        limit_balance: Spending cap allocated to this persona (DZD).
        consumption: Cumulative metered consumption for this persona (DZD).
        api_key_hash: SHA-256 hex digest of the persona's Developer API key.
        is_active: Soft-disable flag for the persona.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        user: Parent ``User`` relationship.
        accounts: Connected source accounts linked to this persona.
        behavioral_rules: Configurable behavioral and negative constraints.
        privacy_settings: One-to-one privacy guard toggles for this persona.
    """

    __tablename__ = "personas"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    status: Mapped[PersonaStatus] = mapped_column(
        Enum(PersonaStatus, name="persona_status_enum", validate_strings=True),
        nullable=False,
        default=PersonaStatus.pending,
    )
    limit_balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    consumption: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        nullable=False,
        default=Decimal("0.00"),
    )
    api_key_hash: Mapped[str | None] = mapped_column(
        String(64),
        unique=True,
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

    user: Mapped["User"] = relationship(
        "User",
        back_populates="personas",
    )
    accounts: Mapped[list["Account"]] = relationship(
        "Account",
        back_populates="persona",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    behavioral_rules: Mapped[list["BehavioralRule"]] = relationship(
        "BehavioralRule",
        back_populates="persona",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    privacy_settings: Mapped["PersonaPrivacySettings | None"] = relationship(
        "PersonaPrivacySettings",
        back_populates="persona",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        Index("ix_personas_user_id", "user_id"),
        Index("ix_personas_status", "status"),
        UniqueConstraint("user_id", "name", name="uq_personas_user_name"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, name, user_id, and status.
        """
        return (
            f"<Persona id={self.id} name={self.name!r}"
            f" user_id={self.user_id} status={self.status}>"
        )


class IndexingJob(Base):
    """Persisted status record for an asynchronous ingestion or indexing job.

    Attributes:
        id: UUID primary key exposed to clients for polling.
        user_id: FK to ``users.id``; owner of the job.
        persona_id: FK to ``personas.id``; persona being populated or indexed.
        job_type: Kind of background work performed by the worker.
        status: Current lifecycle state (pending, indexing, ready, failed).
        platform: Optional source platform label (telegram, reddit, zip export).
        items_total: Number of queued source items (dialogs, pages, archive).
        result: JSON result summary populated after success.
        error: Human-readable failure message populated after failure.
        created_at: Row creation timestamp (UTC).
        started_at: Timestamp when a worker began processing (UTC).
        completed_at: Timestamp when the job reached ready or failed (UTC).
        updated_at: Row last-update timestamp (UTC).
    """

    __tablename__ = "indexing_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    persona_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personas.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_type: Mapped[IndexingJobType] = mapped_column(
        Enum(
            IndexingJobType,
            name="indexing_job_type_enum",
            validate_strings=True,
        ),
        nullable=False,
    )
    status: Mapped[IndexingJobStatus] = mapped_column(
        Enum(
            IndexingJobStatus,
            name="indexing_job_status_enum",
            validate_strings=True,
        ),
        nullable=False,
        default=IndexingJobStatus.pending,
    )
    platform: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    items_total: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    result: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
    )
    error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )

    __table_args__ = (
        Index("ix_indexing_jobs_user_id", "user_id"),
        Index("ix_indexing_jobs_persona_id", "persona_id"),
        Index("ix_indexing_jobs_status", "status"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with job id, type, status, and persona id.
        """
        return (
            f"<IndexingJob id={self.id} type={self.job_type}"
            f" status={self.status} persona_id={self.persona_id}>"
        )


class BehavioralRule(Base):
    """Configurable behavioral rule or negative constraint for a persona.

    Attributes:
        id: UUID primary key.
        persona_id: FK to ``personas.id``; indexed and cascade-deleted.
        rule_type: Whether the rule is a negative constraint or hardcoded rule.
        content: Rule instruction text enforced during inference.
        priority: Ordering weight (lower values are evaluated first).
        is_active: Soft-disable flag for the rule.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        persona: Parent ``Persona`` relationship.
    """

    __tablename__ = "behavioral_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    persona_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personas.id", ondelete="CASCADE"),
        nullable=False,
    )
    rule_type: Mapped[BehavioralRuleType] = mapped_column(
        Enum(
            BehavioralRuleType,
            name="behavioral_rule_type_enum",
            validate_strings=True,
        ),
        nullable=False,
        default=BehavioralRuleType.negative_constraint,
    )
    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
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

    persona: Mapped["Persona"] = relationship(
        "Persona",
        back_populates="behavioral_rules",
    )

    __table_args__ = (
        Index("ix_behavioral_rules_persona_id", "persona_id"),
        Index("ix_behavioral_rules_persona_type", "persona_id", "rule_type"),
        Index("ix_behavioral_rules_persona_priority", "persona_id", "priority"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, persona_id, rule_type, and active state.
        """
        return (
            f"<BehavioralRule id={self.id} persona_id={self.persona_id}"
            f" rule_type={self.rule_type} is_active={self.is_active}>"
        )


class PersonaPrivacySettings(Base):
    """One-to-one privacy guard settings attached to a persona.

    Attributes:
        persona_id: UUID primary key and FK to ``personas.id`` (cascade-deleted).
        never_mention_legal_name: Prevent disclosing the owner's legal name.
        never_share_location: Prevent disclosing home or delivery locations.
        never_share_phone_numbers: Prevent disclosing personal phone numbers.
        never_share_links: Prevent sharing external URLs or links.
        created_at: Row creation timestamp (UTC).
        updated_at: Row last-update timestamp (UTC).
        persona: Parent ``Persona`` relationship.
    """

    __tablename__ = "persona_privacy_settings"

    persona_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personas.id", ondelete="CASCADE"),
        primary_key=True,
    )
    never_mention_legal_name: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )
    never_share_location: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )
    never_share_phone_numbers: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )
    never_share_links: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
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

    persona: Mapped["Persona"] = relationship(
        "Persona",
        back_populates="privacy_settings",
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with persona_id and privacy flags.
        """
        return (
            f"<PersonaPrivacySettings persona_id={self.persona_id}"
            f" legal_name={self.never_mention_legal_name}"
            f" location={self.never_share_location}"
            f" phone={self.never_share_phone_numbers}"
            f" links={self.never_share_links}>"
        )


class Account(Base):
    """Connected source account attached to a persona.

    Represents an imported archive or live account connection on a social
    platform.

    Attributes:
        acc_id: UUID primary key.
        persona_id: FK to ``personas.id``; indexed.
        source: Source platform (instagram, facebook, telegram, whatsapp, reddit).
        acc_name: Account handle or display label on the source platform.
        zip_path: Optional reference path for an uploaded archive (parser is in-memory).
        created_at: Row creation timestamp (UTC).
        persona: Parent ``Persona`` relationship.
        messages: Extracted messages belonging to this account.
    """

    __tablename__ = "accounts"

    acc_id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    persona_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personas.id", ondelete="CASCADE"),
        nullable=False,
    )
    source: Mapped[SourcePlatform] = mapped_column(
        Enum(SourcePlatform, name="source_platform_enum", validate_strings=True),
        nullable=False,
    )
    acc_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    zip_path: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )

    persona: Mapped["Persona"] = relationship(
        "Persona",
        back_populates="accounts",
    )
    messages: Mapped[list["Message"]] = relationship(
        "Message",
        back_populates="account",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (Index("ix_accounts_persona_id", "persona_id"),)

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with acc_id, source, and acc_name.
        """
        return f"<Account acc_id={self.acc_id} source={self.source} acc_name={self.acc_name!r}>"


class Message(Base):
    """Individual extracted message belonging to a connected source account.

    Attributes:
        message_id: Auto-incrementing 64-bit integer primary key.
        acc_id: FK to ``accounts.acc_id``; indexed.
        conversation_id: Platform-specific thread identifier; indexed.
        sender_name: Display name of the message sender.
        is_from_user: ``True`` if authored by the persona's owner, ``False`` otherwise.
        message: Raw or sanitized message body text.
        sent_at: Timestamp when the message was sent (timezone-aware).
        is_selected: Whether the user selected this message for persona training.
        account: Parent ``Account`` relationship.
    """

    __tablename__ = "data_warehouse"

    message_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    acc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.acc_id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    sender_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    is_from_user: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
    )
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    is_selected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )

    account: Mapped["Account"] = relationship(
        "Account",
        back_populates="messages",
    )

    __table_args__ = (
        Index("ix_data_warehouse_acc_id", "acc_id"),
        Index("ix_data_warehouse_conversation_id", "conversation_id"),
        Index(
            "ix_data_warehouse_acc_conv_sent", "acc_id", "conversation_id", "sent_at"
        ),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with message_id, acc_id, and conversation_id.
        """
        return (
            f"<Message message_id={self.message_id} acc_id={self.acc_id}"
            f" conversation_id={self.conversation_id!r}>"
        )


class SocialConnection(Base):
    """Encrypted persistent credentials for Telegram and Reddit connections.

    Stores encrypted ``StringSession`` (Telegram) and encrypted OAuth2 tokens
    (Reddit) in PostgreSQL so credentials survive Redis restarts and cascade
    delete on user purge.
    """

    __tablename__ = "social_connections"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    provider: Mapped[SocialProvider] = mapped_column(
        Enum(SocialProvider, name="social_provider_enum", validate_strings=True),
        nullable=False,
    )
    external_user_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    external_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    encrypted_session_string: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    encrypted_access_token: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    encrypted_refresh_token: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    granted_scope: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )
    status: Mapped[SocialConnectionStatus] = mapped_column(
        Enum(
            SocialConnectionStatus,
            name="social_connection_status_enum",
            validate_strings=True,
        ),
        nullable=False,
        default=SocialConnectionStatus.active,
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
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

    user: Mapped["User"] = relationship(
        "User",
        back_populates="social_connections",
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "provider",
            "external_user_id",
            name="uq_social_connections_user_provider_ext",
        ),
        Index("ix_social_connections_user_provider", "user_id", "provider"),
    )

    def __repr__(self) -> str:
        """Return a developer-readable representation.

        Returns:
            String with id, user_id, provider, and status.
        """
        return (
            f"<SocialConnection id={self.id} user_id={self.user_id}"
            f" provider={self.provider} status={self.status}>"
        )


class TelegramLinkToken(Base):
    """Short-lived one-time deep-link token for ``/start <token>`` binding."""

    __tablename__ = "telegram_link_tokens"

    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )

    __table_args__ = (
        Index("ix_telegram_link_tokens_user_id", "user_id"),
        Index("ix_telegram_link_tokens_expires_at", "expires_at"),
    )


class Escalation(Base):
    """Persistent human-in-the-loop escalation record and reply routing context."""

    __tablename__ = "escalations"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    persona_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personas.id", ondelete="SET NULL"),
        nullable=True,
    )
    owner_chat_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=False,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_id: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    suggested_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    alert_chat_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=True,
    )
    alert_message_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=True,
    )
    alert_html_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    resolved_action: Mapped[str | None] = mapped_column(String(16), nullable=True)
    custom_reply_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    auto_reply_message_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=True,
    )
    auto_reply_decided: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    auto_reply_keep: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_escalations_confidence_range",
        ),
        CheckConstraint(
            "status IN ('pending', 'editing', 'resolved')",
            name="ck_escalations_status",
        ),
        CheckConstraint(
            "resolved_action IN ('approve', 'edit', 'take_over')",
            name="ck_escalations_resolved_action",
        ),
        Index("ix_escalations_workspace_status", "workspace_id", "status"),
        Index("ix_escalations_owner_chat_id", "owner_chat_id"),
    )


class PlatformAutoReplySetting(Base):
    """Per-platform non-destructive auto-reply pause flag."""

    __tablename__ = "platform_auto_reply_settings"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    platform: Mapped[str] = mapped_column(String(32), primary_key=True)
    is_paused: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )


class ContactAutoReplySetting(Base):
    """Per-contact-on-platform auto-reply state (stores WhatsApp BSUID in ``contact_id``)."""

    __tablename__ = "contact_auto_reply_settings"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    platform: Mapped[str] = mapped_column(String(32), primary_key=True)
    contact_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    wa_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    handle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="active",
        server_default="active",
    )
    paused_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'paused_manual', 'paused_until')",
            name="ck_contact_auto_reply_status",
        ),
    )


class BusinessConnection(Base):
    """Telegram Auto-Reply Bot (Secretary Mode) ``business_connection`` record."""

    __tablename__ = "business_connections"

    business_connection_id: Mapped[str] = mapped_column(
        String(255),
        primary_key=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    owner_user_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=False,
    )
    user_chat_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        nullable=False,
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )
    can_reply: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    rights: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_now,
        onupdate=_now,
    )

    __table_args__ = (
        Index("ix_business_connections_workspace_id", "workspace_id"),
        Index("ix_business_connections_user_chat_id", "user_chat_id"),
    )


class ProcessedWebhookEvent(Base):
    """Meta webhook retry deduplication table keyed by ``(platform, account_id, message_id)``."""

    __tablename__ = "processed_webhook_events"

    platform: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (Index("ix_processed_webhook_events_expires_at", "expires_at"),)


class ProcessedTelegramUpdate(Base):
    """Telegram webhook retry deduplication table keyed by ``(bot_name, update_id)``."""

    __tablename__ = "processed_telegram_updates"

    bot_name: Mapped[str] = mapped_column(String(32), primary_key=True)
    update_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (Index("ix_processed_telegram_updates_expires_at", "expires_at"),)
