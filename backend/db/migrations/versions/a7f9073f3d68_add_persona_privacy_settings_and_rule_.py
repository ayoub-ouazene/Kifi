"""Add persona_privacy_settings table and rule priority index.

Revision ID: a7f9073f3d68
Revises: a9c1e3f5b7d9
Create Date: 2027-01-02 11:41:16.742887

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7f9073f3d68"
down_revision: str | None = "a9c1e3f5b7d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``persona_privacy_settings`` and the rule priority index."""
    op.create_table(
        "persona_privacy_settings",
        sa.Column("persona_id", sa.Uuid(), nullable=False),
        sa.Column(
            "never_mention_legal_name",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column(
            "never_share_location",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column(
            "never_share_phone_numbers",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column(
            "never_share_links",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["persona_id"], ["personas.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("persona_id"),
    )
    op.create_index(
        "ix_behavioral_rules_persona_priority",
        "behavioral_rules",
        ["persona_id", "priority"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the rule priority index and ``persona_privacy_settings`` table."""
    op.drop_index(
        "ix_behavioral_rules_persona_priority",
        table_name="behavioral_rules",
    )
    op.drop_table("persona_privacy_settings")
