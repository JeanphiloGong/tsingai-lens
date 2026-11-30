"""Create the Common training-data processing job table."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0109"
down_revision = "20261130_0108"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "training_data_jobs",
        sa.Column("job_id", sa.String(128), primary_key=True),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("output_id", sa.String(128), nullable=False),
        sa.Column("trigger_kind", sa.String(32), nullable=False),
        sa.Column("trigger_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(128)),
        sa.Column("lease_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(512)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "task_id",
            "output_id",
            "trigger_kind",
            "trigger_revision",
            name="uq_training_data_job_trigger",
        ),
    )
    op.create_index(
        "ix_training_data_job_claim",
        "training_data_jobs",
        ["status", "available_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_training_data_job_claim", table_name="training_data_jobs")
    op.drop_table("training_data_jobs")
