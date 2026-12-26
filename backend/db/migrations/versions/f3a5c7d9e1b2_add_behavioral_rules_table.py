"""Add behavioral_rules table for persona constraints and hardcoded rules.

Revision ID: f3a5c7d9e1b2
Revises: e2f4a6b8c0d2
Create Date: 2026-12-24 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a5c7d9e1b2"
down_revision: str | None = "e2f4a6b8c0d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the behavioral_rules table, its enum, and indexes."""
    op.create_table(
        "behavioral_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("persona_id", sa.Uuid(), nullable=False),
        sa.Column(
            "rule_type",
            sa.Enum(
                "negative_constraint",
                "hardcoded_rule",
                name="behavioral_rule_type_enum",
            ),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["persona_id"], ["personas.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_behavioral_rules_persona_id",
        "behavioral_rules",
        ["persona_id"],
        unique=False,
    )
    op.create_index(
        "ix_behavioral_rules_persona_type",
        "behavioral_rules",
        ["persona_id", "rule_type"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the behavioral_rules table, indexes, and PostgreSQL enum type."""
    op.drop_index(
        "ix_behavioral_rules_persona_type",
        table_name="behavioral_rules",
    )
    op.drop_index(
        "ix_behavioral_rules_persona_id",
        table_name="behavioral_rules",
    )
    op.drop_table("behavioral_rules")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("DROP TYPE IF EXISTS behavioral_rule_type_enum"))
