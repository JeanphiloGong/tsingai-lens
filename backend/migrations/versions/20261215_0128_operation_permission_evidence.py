"""Persist effective Workspace policy evidence on Agent Operations."""

from alembic import op
import sqlalchemy as sa


revision = "20261215_0128"
down_revision = "20261214_0127"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_operations",
        sa.Column("effective_permission_mode", sa.String(16), nullable=True),
    )
    op.add_column(
        "agent_operations",
        sa.Column("authorization_revision", sa.BigInteger(), nullable=True),
    )
    op.create_check_constraint(
        "agent_operation_permission_mode_valid",
        "agent_operations",
        "effective_permission_mode IS NULL OR effective_permission_mode IN "
        "('auto', 'confirm', 'read_only')",
    )
    op.create_check_constraint(
        "agent_operation_authorization_revision_valid",
        "agent_operations",
        "authorization_revision IS NULL OR authorization_revision >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_agent_operations_agent_operation_authorization_revision_valid"),
        "agent_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_agent_operations_agent_operation_permission_mode_valid"),
        "agent_operations",
        type_="check",
    )
    op.drop_column("agent_operations", "authorization_revision")
    op.drop_column("agent_operations", "effective_permission_mode")
