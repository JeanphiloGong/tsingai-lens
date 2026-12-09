"""Backfill effective Workspace policy evidence on legacy Operations."""

from alembic import op
import sqlalchemy as sa


revision = "20261216_0129"
down_revision = "20261215_0128"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE agent_operations AS operation "
            "SET effective_permission_mode = COALESCE("
            "operation.effective_permission_mode, task.permission_mode), "
            "authorization_revision = COALESCE("
            "operation.authorization_revision, task.permission_revision) "
            "FROM agent_tasks AS task "
            "WHERE operation.task_id = task.task_id "
            "AND (operation.effective_permission_mode IS NULL "
            "OR operation.authorization_revision IS NULL)"
        )
    )


def downgrade() -> None:
    raise RuntimeError("Restore the pre-backfill PostgreSQL backup.")
