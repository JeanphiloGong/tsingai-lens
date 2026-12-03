"""Persist safe, ordered Agent Task transcript entries."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261208_0118"
down_revision = "20261207_0117"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_task_messages",
        sa.Column("entry_id", sa.String(128), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(128),
            sa.ForeignKey("agent_tasks.task_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("checkpoint_revision", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("model_turn_id", sa.String(128)),
        sa.Column("operation_id", sa.String(128)),
        sa.Column("tool_call_id", sa.String(128)),
        sa.Column("tool_name", sa.String(128)),
        sa.Column("text", sa.Text()),
        sa.Column("summary", sa.Text()),
        sa.Column("safe_input", postgresql.JSONB()),
        sa.Column("safe_output", sa.Text()),
        sa.Column("output_truncated", sa.Boolean()),
        sa.Column("message_id", sa.String(128)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("sequence >= 1", name="agent_task_message_sequence_valid"),
        sa.CheckConstraint(
            "kind IN ('narration', 'tool_use', 'tool_result', 'error', 'final_message_ref')",
            name="agent_task_message_kind_valid",
        ),
        sa.CheckConstraint(
            "kind <> 'final_message_ref' OR message_id IS NOT NULL",
            name="agent_task_message_final_ref_required",
        ),
        sa.UniqueConstraint(
            "task_id", "sequence", name="agent_task_message_task_sequence_unique"
        ),
    )
    op.create_index(
        "agent_task_message_task_revision_idx",
        "agent_task_messages",
        ["task_id", "checkpoint_revision"],
    )


def downgrade() -> None:
    op.drop_index(
        "agent_task_message_task_revision_idx", table_name="agent_task_messages"
    )
    op.drop_table("agent_task_messages")
