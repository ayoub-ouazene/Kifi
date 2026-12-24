"""Add escalation, auto-reply control, business_connections, and dedup tables.

Revision ID: e2f4a6b8c0d2
Revises: d1e2f3a4b5c6
Create Date: 2026-12-24 13:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e2f4a6b8c0d2"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend users and add bot, live-adapter, and deduplication tables."""
    # 1. Extend users with Telegram linking & global auto-reply pause flag.
    op.add_column(
        "users",
        sa.Column(
            "telegram_chat_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column("telegram_username", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "global_auto_reply_paused",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_index(
        "ix_users_telegram_chat_id",
        "users",
        ["telegram_chat_id"],
        unique=True,
    )

    # 2. telegram_link_tokens
    op.create_table(
        "telegram_link_tokens",
        sa.Column("token", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("token"),
    )
    op.create_index(
        "ix_telegram_link_tokens_user_id",
        "telegram_link_tokens",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_telegram_link_tokens_expires_at",
        "telegram_link_tokens",
        ["expires_at"],
        unique=False,
    )

    # 3. escalations
    op.create_table(
        "escalations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("persona_id", sa.Uuid(), nullable=True),
        sa.Column(
            "owner_chat_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=255), nullable=True),
        sa.Column("contact_id", sa.String(length=255), nullable=False),
        sa.Column("contact_name", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("suggested_draft", sa.Text(), nullable=True),
        sa.Column(
            "alert_chat_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "alert_message_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column("alert_html_text", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("resolved_action", sa.String(length=16), nullable=True),
        sa.Column("custom_reply_text", sa.Text(), nullable=True),
        sa.Column(
            "auto_reply_message_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=True,
        ),
        sa.Column(
            "auto_reply_decided",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("auto_reply_keep", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_escalations_confidence_range",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'editing', 'resolved')",
            name="ck_escalations_status",
        ),
        sa.CheckConstraint(
            "resolved_action IN ('approve', 'edit', 'take_over')",
            name="ck_escalations_resolved_action",
        ),
        sa.ForeignKeyConstraint(["persona_id"], ["personas.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["workspace_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_escalations_workspace_status",
        "escalations",
        ["workspace_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_escalations_owner_chat_id",
        "escalations",
        ["owner_chat_id"],
        unique=False,
    )

    # 4. platform_auto_reply_settings
    op.create_table(
        "platform_auto_reply_settings",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column(
            "is_paused",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workspace_id", "platform"),
    )

    # 5. contact_auto_reply_settings
    op.create_table(
        "contact_auto_reply_settings",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("contact_id", sa.String(length=255), nullable=False),
        sa.Column("wa_id", sa.String(length=64), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("handle", sa.String(length=255), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="active",
        ),
        sa.Column("paused_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'paused_manual', 'paused_until')",
            name="ck_contact_auto_reply_status",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workspace_id", "platform", "contact_id"),
    )

    # 6. business_connections
    op.create_table(
        "business_connections",
        sa.Column("business_connection_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "owner_user_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "user_chat_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "is_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "can_reply",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "rights",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("business_connection_id"),
    )
    op.create_index(
        "ix_business_connections_workspace_id",
        "business_connections",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_business_connections_user_chat_id",
        "business_connections",
        ["user_chat_id"],
        unique=False,
    )

    # 7. processed_webhook_events
    op.create_table(
        "processed_webhook_events",
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("account_id", sa.String(length=255), nullable=False),
        sa.Column("message_id", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("platform", "account_id", "message_id"),
    )
    op.create_index(
        "ix_processed_webhook_events_expires_at",
        "processed_webhook_events",
        ["expires_at"],
        unique=False,
    )

    # 8. processed_telegram_updates
    op.create_table(
        "processed_telegram_updates",
        sa.Column("bot_name", sa.String(length=32), nullable=False),
        sa.Column(
            "update_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("bot_name", "update_id"),
    )
    op.create_index(
        "ix_processed_telegram_updates_expires_at",
        "processed_telegram_updates",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop bot, live-adapter, and deduplication tables and revert users columns."""
    op.drop_index(
        "ix_processed_telegram_updates_expires_at",
        table_name="processed_telegram_updates",
    )
    op.drop_table("processed_telegram_updates")

    op.drop_index(
        "ix_processed_webhook_events_expires_at",
        table_name="processed_webhook_events",
    )
    op.drop_table("processed_webhook_events")

    op.drop_index(
        "ix_business_connections_user_chat_id",
        table_name="business_connections",
    )
    op.drop_index(
        "ix_business_connections_workspace_id",
        table_name="business_connections",
    )
    op.drop_table("business_connections")

    op.drop_table("contact_auto_reply_settings")
    op.drop_table("platform_auto_reply_settings")

    op.drop_index("ix_escalations_owner_chat_id", table_name="escalations")
    op.drop_index("ix_escalations_workspace_status", table_name="escalations")
    op.drop_table("escalations")

    op.drop_index(
        "ix_telegram_link_tokens_expires_at", table_name="telegram_link_tokens"
    )
    op.drop_index("ix_telegram_link_tokens_user_id", table_name="telegram_link_tokens")
    op.drop_table("telegram_link_tokens")

    op.drop_index("ix_users_telegram_chat_id", table_name="users")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("global_auto_reply_paused")
        batch_op.drop_column("telegram_username")
        batch_op.drop_column("telegram_chat_id")
