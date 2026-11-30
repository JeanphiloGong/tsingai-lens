"""Record Feedback changes used to refresh training-data candidates."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0110"
down_revision = "20261130_0109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "training_data_feedback_events",
        sa.Column("feedback_event_id", sa.String(128), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("output_id", sa.String(128), nullable=False),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("feedback_revision", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "user_id",
            "output_id",
            "feedback_revision",
            name="uq_training_data_feedback_event_revision",
        ),
        sa.CheckConstraint(
            "action IN ('upsert', 'delete')",
            name="training_data_feedback_event_action_valid",
        ),
    )
    op.create_index(
        "ix_training_data_feedback_event_output",
        "training_data_feedback_events",
        ["user_id", "output_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_training_data_feedback_event_output",
        table_name="training_data_feedback_events",
    )
    op.drop_table("training_data_feedback_events")
