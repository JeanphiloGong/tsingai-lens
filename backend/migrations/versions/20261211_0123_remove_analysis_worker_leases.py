"""Remove retired worker lease fields from ObjectiveAnalysis."""

from alembic import op
import sqlalchemy as sa

revision = "20261211_0123"
down_revision = "20261211_0122"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {item["name"] for item in inspector.get_columns("objective_analyses")}
    indexes = {item["name"] for item in inspector.get_indexes("objective_analyses")}
    if "ix_objective_analyses_worker_claim" in indexes:
        op.drop_index("ix_objective_analyses_worker_claim", table_name="objective_analyses")
    for name in ("heartbeat_at", "lease_expires_at", "lease_version", "worker_id"):
        if name in columns:
            op.drop_column("objective_analyses", name)


def downgrade() -> None:
    op.add_column("objective_analyses", sa.Column("worker_id", sa.String(length=255), nullable=True))
    op.add_column(
        "objective_analyses",
        sa.Column("lease_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "objective_analyses",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "objective_analyses",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_objective_analyses_worker_claim",
        "objective_analyses",
        ["status", "lease_expires_at", "created_at"],
    )
