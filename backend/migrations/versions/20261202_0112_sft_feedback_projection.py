"""Add current Feedback projection fields to training-data Candidates."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261202_0112"
down_revision = "20261202_0111"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "training_data_candidates",
        sa.Column("feedback_revision", sa.Integer(), nullable=True),
    )
    op.add_column(
        "training_data_candidates",
        sa.Column(
            "feedback",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("training_data_candidates", "feedback")
    op.drop_column("training_data_candidates", "feedback_revision")
