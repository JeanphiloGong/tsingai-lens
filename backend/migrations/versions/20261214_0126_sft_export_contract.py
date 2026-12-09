"""Persist the server-selected SFT export contract."""

from alembic import op
import sqlalchemy as sa


revision = "20261214_0126"
down_revision = "20261213_0125"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sft_export_runs",
        sa.Column(
            "dataset_contract",
            sa.String(32),
            nullable=False,
            server_default="sft-v1",
        ),
    )


def downgrade() -> None:
    op.drop_column("sft_export_runs", "dataset_contract")
