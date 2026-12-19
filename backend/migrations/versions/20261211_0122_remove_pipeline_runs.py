"""Remove the retired PipelineRun technical execution table."""

from alembic import context, op
import sqlalchemy as sa

revision = "20261211_0122"
down_revision = "20261211_0121"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "pipeline_runs" in sa.inspect(bind).get_table_names():
        op.execute("LOCK TABLE pipeline_runs IN ACCESS EXCLUSIVE MODE")
        if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM pipeline_runs)")):
            if context.get_x_argument(as_dictionary=True).get("pipeline_history_archived") != "true":
                raise RuntimeError("Verify the PipelineRun archive before retirement")
        op.drop_table("pipeline_runs")


def downgrade() -> None:
    raise RuntimeError("PipelineRun storage was retired and cannot be restored")
