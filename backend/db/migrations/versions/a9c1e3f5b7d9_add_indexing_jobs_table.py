"""Add indexing_jobs table for asynchronous ingestion and indexing workers.

Revision ID: a9c1e3f5b7d9
Revises: f3a5c7d9e1b2
Create Date: 2026-12-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a9c1e3f5b7d9"
down_revision: str | None = "f3a5c7d9e1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the indexing_jobs table, enums, and indexes."""
    op.create_table(
        "indexing_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("persona_id", sa.Uuid(), nullable=False),
        sa.Column(
            "job_type",
            sa.Enum(
                "ingest_telegram",
                "ingest_reddit",
                "ingest_zip",
                "index_rag",
                name="indexing_job_type_enum",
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
                name="indexing_job_status_enum",
            ),
            nullable=False,
        ),
        sa.Column("platform", sa.String(length=32), nullable=True),
        sa.Column(
            "items_total",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "result",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["persona_id"], ["personas.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_indexing_jobs_user_id",
        "indexing_jobs",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_indexing_jobs_persona_id",
        "indexing_jobs",
        ["persona_id"],
        unique=False,
    )
    op.create_index(
        "ix_indexing_jobs_status",
        "indexing_jobs",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the indexing_jobs table, indexes, and PostgreSQL enum types."""
    op.drop_index("ix_indexing_jobs_status", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_persona_id", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_user_id", table_name="indexing_jobs")
    op.drop_table("indexing_jobs")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("DROP TYPE IF EXISTS indexing_job_status_enum"))
        bind.execute(sa.text("DROP TYPE IF EXISTS indexing_job_type_enum"))
