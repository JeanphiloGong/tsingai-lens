"""Add SFT annotation and decision fields to training-data Candidates."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261203_0113"
down_revision = "20261202_0112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "training_data_candidates",
        sa.Column("annotation", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "training_data_candidates",
        sa.Column("decision", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("training_data_candidates", "decision")
    op.drop_column("training_data_candidates", "annotation")
