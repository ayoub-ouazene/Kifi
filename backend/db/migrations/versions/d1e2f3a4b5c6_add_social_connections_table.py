"""Add social_connections table for encrypted Telegram and Reddit credentials.

Revision ID: d1e2f3a4b5c6
Revises: c7e9a1b2d4f8
Create Date: 2026-12-19 23:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c7e9a1b2d4f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the social_connections table and its indexes."""
    op.create_table(
        "social_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "provider",
            sa.Enum("telegram", "reddit", name="social_provider_enum"),
            nullable=False,
        ),
        sa.Column("external_user_id", sa.String(length=255), nullable=False),
        sa.Column("external_username", sa.String(length=255), nullable=True),
        sa.Column("encrypted_session_string", sa.Text(), nullable=True),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_scope", sa.String(length=512), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "expired",
                "revoked",
                name="social_connection_status_enum",
            ),
            nullable=False,
        ),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "provider",
            "external_user_id",
            name="uq_social_connections_user_provider_ext",
        ),
    )
    op.create_index(
        "ix_social_connections_user_provider",
        "social_connections",
        ["user_id", "provider"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the social_connections table and PostgreSQL enum types."""
    op.drop_index(
        "ix_social_connections_user_provider", table_name="social_connections"
    )
    op.drop_table("social_connections")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("DROP TYPE IF EXISTS social_connection_status_enum"))
        bind.execute(sa.text("DROP TYPE IF EXISTS social_provider_enum"))
