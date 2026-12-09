"""Create the current normalized training-data candidate projection."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261202_0111"
down_revision = "20261201_0109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "training_data_candidates",
        sa.Column("candidate_id", sa.String(128), primary_key=True),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("output_id", sa.String(128), nullable=False),
        sa.Column("processing_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("normalized_payload", postgresql.JSONB(), nullable=False),
        sa.Column("redactions", postgresql.JSONB(), nullable=False),
        sa.Column("exclusions", postgresql.JSONB(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("task_family", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "task_id", "output_id", name="uq_training_data_candidate_output"
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'excluded', 'failed')",
            name="training_data_candidate_status_valid",
        ),
    )
    op.create_index(
        "ix_training_data_candidate_filter",
        "training_data_candidates",
        ["status", "completed_at", "task_family"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_training_data_candidate_filter",
        table_name="training_data_candidates",
    )
    op.drop_table("training_data_candidates")
