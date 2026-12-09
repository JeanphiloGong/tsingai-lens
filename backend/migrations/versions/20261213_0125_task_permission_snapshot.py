"""Persist the Workspace permission snapshot on Agent Tasks."""

from alembic import op
import sqlalchemy as sa


revision = "20261213_0125"
down_revision = "20261212_0124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_tasks",
        sa.Column(
            "permission_mode",
            sa.String(16),
            nullable=False,
            server_default="auto",
        ),
    )
    op.add_column(
        "agent_tasks",
        sa.Column(
            "permission_revision",
            sa.BigInteger(),
            nullable=False,
            server_default="1",
        ),
    )
    # Pre-V2 Tasks have no acceptance snapshot. Initialize them from their owner.
    op.execute("""
        UPDATE agent_tasks AS t
        SET permission_mode = w.agent_permission_mode,
            permission_revision = w.agent_permission_revision
        FROM chat_conversations AS c JOIN workspaces AS w USING (workspace_id)
        WHERE t.session_id = c.conversation_id
          AND (t.permission_mode, t.permission_revision) <>
              (w.agent_permission_mode, w.agent_permission_revision)
    """)
    op.execute("""
        UPDATE agent_tasks AS t
        SET permission_mode = w.agent_permission_mode,
            permission_revision = w.agent_permission_revision
        FROM research_work_items AS i JOIN workspaces AS w USING (workspace_id)
        WHERE t.work_item_id = i.work_item_id
          AND (t.permission_mode, t.permission_revision) <>
              (w.agent_permission_mode, w.agent_permission_revision)
    """)
    op.create_check_constraint(
        "agent_task_permission_mode_valid",
        "agent_tasks",
        "permission_mode IN ('auto', 'confirm', 'read_only')",
    )
    op.create_check_constraint(
        "agent_task_permission_revision_valid",
        "agent_tasks",
        "permission_revision >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_agent_tasks_agent_task_permission_revision_valid"),
        "agent_tasks",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_agent_tasks_agent_task_permission_mode_valid"),
        "agent_tasks",
        type_="check",
    )
    op.drop_column("agent_tasks", "permission_revision")
    op.drop_column("agent_tasks", "permission_mode")
