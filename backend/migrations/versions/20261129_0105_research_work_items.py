"""Create the Research Work Item persistence boundary."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261129_0105"
down_revision = "b71000000008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_work_items",
        sa.Column("work_item_id", sa.String(64), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.String(64),
            sa.ForeignKey("workspaces.workspace_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("current_stage", sa.String(64), nullable=False),
        sa.Column("objective_id", sa.String(128), nullable=True),
        sa.Column(
            "parent_work_item_id",
            sa.String(64),
            sa.ForeignKey("research_work_items.work_item_id"),
            nullable=True,
        ),
        sa.Column("document_ids", postgresql.JSONB(), nullable=False),
        sa.Column(
            "input_revision_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "output_revision_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "requires_user_confirmation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("blocked_reason", sa.Text(), nullable=True),
        sa.Column(
            "revision", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('workspace_analysis', 'objective_research')",
            name="research_work_item_kind_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'waiting_for_review', 'blocked', 'completed', 'failed', 'cancelled')",
            name="research_work_item_status_valid",
        ),
        sa.CheckConstraint(
            "current_stage <> ''", name="research_work_item_stage_not_empty"
        ),
        sa.CheckConstraint(
            "revision >= 0", name="research_work_item_revision_non_negative"
        ),
    )
    op.create_index(
        "ix_work_item_scope",
        "research_work_items",
        ["workspace_id", "status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_table("research_work_items")
