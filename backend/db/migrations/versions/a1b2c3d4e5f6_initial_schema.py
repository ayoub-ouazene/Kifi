"""Initial schema: users, workspaces, and personas tables.

Revision ID: a1b2c3d4e5f6
Revises:
Create Date: 2026-11-29 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the users, workspaces, and personas tables with all indexes.

    Enum columns use native types on PostgreSQL and VARCHAR on other dialects
    (e.g. SQLite used in the test suite).
    """
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column(
            "auth_provider",
            sa.Enum("local", "google", "meta", name="auth_provider_enum"),
            nullable=False,
        ),
        sa.Column("provider_user_id", sa.String(length=255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index(
        op.f("ix_users_auth_provider"), "users", ["auth_provider"], unique=False
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=False)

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
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending", "indexing", "ready", "failed", name="persona_status_enum"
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


def downgrade() -> None:
    """Drop personas, workspaces, and users tables along with their indexes.

    PostgreSQL enum types are dropped after the tables that reference them.
    Other dialects (e.g. SQLite) silently ignore the type-drop calls.
    """
    op.drop_index(op.f("ix_personas_workspace_id"), table_name="personas")
    op.drop_index(op.f("ix_personas_status"), table_name="personas")
    op.drop_table("personas")

    op.drop_index(op.f("ix_workspaces_owner_id"), table_name="workspaces")
    op.drop_table("workspaces")

    op.drop_index(op.f("ix_users_auth_provider"), table_name="users")
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_table("users")

    # Drop PostgreSQL enum types; this is a no-op on SQLite and other dialects.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("DROP TYPE IF EXISTS persona_status_enum"))
        bind.execute(sa.text("DROP TYPE IF EXISTS source_platform_enum"))
        bind.execute(sa.text("DROP TYPE IF EXISTS auth_provider_enum"))
