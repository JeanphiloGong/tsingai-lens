"""Rename the training-data job type field."""

from alembic import op


revision = "20261205_0115"
down_revision = "20261204_0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "training_data_jobs",
        "trigger_kind",
        new_column_name="job_type",
    )


def downgrade() -> None:
    op.alter_column(
        "training_data_jobs",
        "job_type",
        new_column_name="trigger_kind",
    )
