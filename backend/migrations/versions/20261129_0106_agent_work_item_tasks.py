"""Allow Agent Tasks to be owned directly by Research Work Items."""

from alembic import op
import sqlalchemy as sa


revision = "20261129_0106"
down_revision = "20261129_0105"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_tasks", sa.Column("work_item_id", sa.String(64), nullable=True))
    op.add_column(
        "agent_tasks", sa.Column("work_item_revision", sa.Integer(), nullable=True)
    )
    op.alter_column("agent_tasks", "session_id", nullable=True)

    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS chat_task_trigger_kind_valid"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS ck_agent_tasks_chat_task_trigger_kind_valid"
        )
    )
    op.create_check_constraint(
        "chat_task_trigger_kind_valid",
        "agent_tasks",
        "trigger_kind IN ('user_message', 'approval', 'retry', 'schedule', 'system', 'research_stage')",
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS chat_task_completed_message_valid"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS ck_agent_tasks_chat_task_completed_message_valid"
        )
    )
    op.create_check_constraint(
        "chat_task_completed_message_valid",
        "agent_tasks",
        "status <> 'completed' OR final_message_id IS NOT NULL OR work_item_id IS NOT NULL",
    )
    op.create_foreign_key(
        "agent_tasks_work_item_fk",
        "agent_tasks",
        "research_work_items",
        ["work_item_id"],
        ["work_item_id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "agent_task_identity_exclusive",
        "agent_tasks",
        "(session_id IS NOT NULL AND work_item_id IS NULL) OR "
        "(session_id IS NULL AND work_item_id IS NOT NULL)",
    )
    op.create_check_constraint(
        "agent_task_work_item_revision_valid",
        "agent_tasks",
        "work_item_id IS NULL OR "
        "(work_item_revision IS NOT NULL AND work_item_revision >= 0)",
    )
    op.create_index(
        "agent_work_item_active_task_idx",
        "agent_tasks",
        ["work_item_id", "status", "updated_at"],
    )

    op.create_table(
        "research_work_item_tasks",
        sa.Column("work_item_id", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("work_item_revision", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["work_item_id"], ["research_work_items.work_item_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["agent_tasks.task_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("work_item_id", "task_id"),
        sa.UniqueConstraint(
            "work_item_id",
            "work_item_revision",
            name="research_work_item_task_revision_unique",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM agent_tasks WHERE work_item_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("finish Research Tasks before removing direct Task identity")

    op.drop_table("research_work_item_tasks")
    op.drop_index("agent_work_item_active_task_idx", table_name="agent_tasks")
    op.drop_constraint("agent_task_work_item_revision_valid", "agent_tasks", type_="check")
    op.drop_constraint("agent_task_identity_exclusive", "agent_tasks", type_="check")
    op.drop_constraint("agent_tasks_work_item_fk", "agent_tasks", type_="foreignkey")
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS chat_task_completed_message_valid"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS ck_agent_tasks_chat_task_completed_message_valid"
        )
    )
    op.create_check_constraint(
        "chat_task_completed_message_valid",
        "agent_tasks",
        "(status = 'completed') = (final_message_id IS NOT NULL)",
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS chat_task_trigger_kind_valid"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE agent_tasks DROP CONSTRAINT IF EXISTS ck_agent_tasks_chat_task_trigger_kind_valid"
        )
    )
    op.create_check_constraint(
        "chat_task_trigger_kind_valid",
        "agent_tasks",
        "trigger_kind IN ('user_message', 'approval', 'retry', 'schedule', 'system')",
    )
    op.alter_column("agent_tasks", "session_id", nullable=False)
    op.drop_column("agent_tasks", "work_item_revision")
    op.drop_column("agent_tasks", "work_item_id")
