"""Restructure personas for user ownership and add accounts and messages tables.

Revision ID: 6db3ce4499b5
Revises: a1b2c3d4e5f6
Create Date: 2026-12-07 15:19:15.331373

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6db3ce4499b5"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Restructure users/personas, drop workspaces, and add accounts & messages.

    Reuses the existing PostgreSQL enum types ``source_platform_enum`` and
    ``persona_status_enum`` created in revision ``a1b2c3d4e5f6`` via
    ``create_type=False``.
    """
    # 1. Drop the old personas table first (it holds a FK to workspaces),
    #    then drop workspaces.
    op.drop_index(op.f("ix_personas_workspace_id"), table_name="personas")
    op.drop_index(op.f("ix_personas_status"), table_name="personas")
    op.drop_table("personas")

    op.drop_index(op.f("ix_workspaces_owner_id"), table_name="workspaces")
    op.drop_table("workspaces")

    # 2. Extend users with wallet balance and premium flag.
    op.add_column(
        "users",
        sa.Column(
            "g_balance",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "is_premium",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    # 3. Create the restructured personas table hanging directly off users.
    op.create_table(
        "personas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "indexing",
                "ready",
                "failed",
                name="persona_status_enum",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("limit_balance", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("consumption", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("api_key_hash", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("api_key_hash"),
        sa.UniqueConstraint("user_id", "name", name="uq_personas_user_name"),
    )
    op.create_index("ix_personas_status", "personas", ["status"], unique=False)
    op.create_index("ix_personas_user_id", "personas", ["user_id"], unique=False)

    # 4. Create accounts (table_4) linked to personas.
    op.create_table(
        "accounts",
        sa.Column("acc_id", sa.Uuid(), nullable=False),
        sa.Column("persona_id", sa.Uuid(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "instagram",
                "facebook",
                "telegram",
                "whatsapp",
                "reddit",
                name="source_platform_enum",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("acc_name", sa.String(length=255), nullable=False),
        sa.Column("zip_path", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["persona_id"], ["personas.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("acc_id"),
    )
    op.create_index("ix_accounts_persona_id", "accounts", ["persona_id"], unique=False)

    # 5. Create messages (table_3) linked to accounts.
    op.create_table(
        "messages",
        sa.Column(
            "message_id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("acc_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.String(length=255), nullable=False),
        sa.Column("sender_name", sa.String(length=255), nullable=False),
        sa.Column("is_from_user", sa.Boolean(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_selected", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["acc_id"], ["accounts.acc_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("message_id"),
    )
    op.create_index(
        "ix_messages_acc_conv_sent",
        "messages",
        ["acc_id", "conversation_id", "sent_at"],
        unique=False,
    )
    op.create_index("ix_messages_acc_id", "messages", ["acc_id"], unique=False)
    op.create_index(
        "ix_messages_conversation_id", "messages", ["conversation_id"], unique=False
    )


def downgrade() -> None:
    """Revert to the initial workspace-based schema."""
    op.drop_index("ix_messages_conversation_id", table_name="messages")
    op.drop_index("ix_messages_acc_id", table_name="messages")
    op.drop_index("ix_messages_acc_conv_sent", table_name="messages")
    op.drop_table("messages")

    op.drop_index("ix_accounts_persona_id", table_name="accounts")
    op.drop_table("accounts")

    op.drop_index("ix_personas_user_id", table_name="personas")
    op.drop_index("ix_personas_status", table_name="personas")
    op.drop_table("personas")

    op.drop_column("users", "is_premium")
    op.drop_column("users", "g_balance")

    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_workspaces_owner_id"), "workspaces", ["owner_id"], unique=False
    )

    op.create_table(
        "personas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "source_platform",
            sa.Enum(
                "instagram",
                "facebook",
                "telegram",
                "whatsapp",
                "reddit",
                name="source_platform_enum",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "indexing",
                "ready",
                "failed",
                name="persona_status_enum",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_personas_workspace_name"),
    )
    op.create_index(op.f("ix_personas_status"), "personas", ["status"], unique=False)
    op.create_index(
        op.f("ix_personas_workspace_id"), "personas", ["workspace_id"], unique=False
    )
