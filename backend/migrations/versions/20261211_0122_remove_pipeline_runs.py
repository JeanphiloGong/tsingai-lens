"""Remove the retired PipelineRun technical execution table."""

from alembic import op
import sqlalchemy as sa

revision = "20261211_0122"
down_revision = "20261211_0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "pipeline_runs" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("pipeline_runs")


def downgrade() -> None:
    raise RuntimeError("PipelineRun storage was retired and cannot be restored")
