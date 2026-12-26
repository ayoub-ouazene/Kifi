"""Rename messages table to data_warehouse.

Revision ID: c7e9a1b2d4f8
Revises: 6db3ce4499b5
Create Date: 2026-12-09 15:10:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e9a1b2d4f8"
down_revision: str | None = "6db3ce4499b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Rename the messages table and its indexes to data_warehouse."""
    op.drop_index("ix_messages_acc_conv_sent", table_name="messages")
    op.drop_index("ix_messages_acc_id", table_name="messages")
    op.drop_index("ix_messages_conversation_id", table_name="messages")

    op.rename_table("messages", "data_warehouse")

    op.create_index(
        "ix_data_warehouse_acc_id", "data_warehouse", ["acc_id"], unique=False
    )
    op.create_index(
        "ix_data_warehouse_conversation_id",
        "data_warehouse",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_data_warehouse_acc_conv_sent",
        "data_warehouse",
        ["acc_id", "conversation_id", "sent_at"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the data_warehouse table and its indexes back to messages."""
    op.drop_index("ix_data_warehouse_acc_conv_sent", table_name="data_warehouse")
    op.drop_index("ix_data_warehouse_conversation_id", table_name="data_warehouse")
    op.drop_index("ix_data_warehouse_acc_id", table_name="data_warehouse")

    op.rename_table("data_warehouse", "messages")

    op.create_index("ix_messages_acc_id", "messages", ["acc_id"], unique=False)
    op.create_index(
        "ix_messages_conversation_id", "messages", ["conversation_id"], unique=False
    )
    op.create_index(
        "ix_messages_acc_conv_sent",
        "messages",
        ["acc_id", "conversation_id", "sent_at"],
        unique=False,
    )
