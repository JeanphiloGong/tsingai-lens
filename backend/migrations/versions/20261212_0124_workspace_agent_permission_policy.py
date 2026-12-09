"""Persist the Workspace Agent permission policy."""

from alembic import op
import sqlalchemy as sa


revision = "20261212_0124"
down_revision = "20261211_0123"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "agent_permission_mode",
            sa.String(16),
            nullable=False,
            server_default="auto",
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "agent_permission_revision",
            sa.BigInteger(),
            nullable=False,
            server_default="1",
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column("agent_permission_updated_by", sa.String(64), nullable=True),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "agent_permission_updated_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "workspace_agent_permission_mode_valid",
        "workspaces",
        "agent_permission_mode IN ('auto', 'confirm', 'read_only')",
    )
    op.create_check_constraint(
        "workspace_agent_permission_revision_valid",
        "workspaces",
        "agent_permission_revision >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_workspaces_workspace_agent_permission_revision_valid",
        "workspaces",
    )
    op.drop_constraint(
        "ck_workspaces_workspace_agent_permission_mode_valid",
        "workspaces",
    )
    op.drop_column("workspaces", "agent_permission_updated_at")
    op.drop_column("workspaces", "agent_permission_updated_by")
    op.drop_column("workspaces", "agent_permission_revision")
    op.drop_column("workspaces", "agent_permission_mode")
