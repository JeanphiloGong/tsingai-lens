"""Add Work Item ownership to ModelCall audit records."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0107"
down_revision = "20261129_0106"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_model_calls", sa.Column("work_item_id", sa.String(64), nullable=True))
    op.alter_column("chat_model_calls", "session_id", nullable=True)
    op.create_foreign_key(
        "chat_model_calls_work_item_fk",
        "chat_model_calls",
        "research_work_items",
        ["work_item_id"],
        ["work_item_id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM chat_model_calls WHERE work_item_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("finish Research ModelCall history before downgrade")
    op.drop_constraint("chat_model_calls_work_item_fk", "chat_model_calls", type_="foreignkey")
    op.alter_column("chat_model_calls", "session_id", nullable=False)
    op.drop_column("chat_model_calls", "work_item_id")
