"""Associate one visible Conversation timeline with each Work Item."""

from alembic import op
import sqlalchemy as sa


revision = "20261201_0109"
down_revision = "20261130_0110"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_conversations",
        sa.Column("work_item_id", sa.String(64), nullable=True),
    )
    op.create_foreign_key(
        "chat_conversations_work_item_fk",
        "chat_conversations",
        "research_work_items",
        ["work_item_id"],
        ["work_item_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "chat_conversations_work_item_unique",
        "chat_conversations",
        ["work_item_id"],
        unique=True,
        postgresql_where=sa.text("work_item_id IS NOT NULL"),
    )
    op.drop_constraint(
        "research_work_item_task_revision_unique",
        "research_work_item_tasks",
        type_="unique",
    )


def downgrade() -> None:
    op.create_unique_constraint(
        "research_work_item_task_revision_unique",
        "research_work_item_tasks",
        ["work_item_id", "work_item_revision"],
    )
    op.drop_index(
        "chat_conversations_work_item_unique",
        table_name="chat_conversations",
    )
    op.drop_constraint(
        "chat_conversations_work_item_fk",
        "chat_conversations",
        type_="foreignkey",
    )
    op.drop_column("chat_conversations", "work_item_id")
