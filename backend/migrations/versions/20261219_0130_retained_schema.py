"""Converge fresh and upgraded schemas without rebuilding historical data."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261219_0130"
down_revision = "20261216_0129"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("objective_legacy_archive"):
        # Older builds already ran the original destructive 0117. Create only
        # the empty schema. Recovery of removed versions needs the old dump.
        original = op.get_context().script.get_revision("20261207_0117")
        original.module._create_archive_table(bind)

    # 0038's bundled baseline uses JSONB here. Installations upgraded through
    # 0050 and 0051 store JSON. Keep the latter representation, which also
    # preserves original JSON key order and duplicate keys in deployed rows.
    for table, fields in (
        ("evaluation_gold_sets", ("items",)),
        ("evaluation_prediction_snapshots", ("items",)),
        ("evaluation_runs", ("scores", "failures")),
        ("workspaces", ("discovery_document_inputs", "discovery_objective_ids", "discovery_study_dispositions")),
    ):
        columns = {column["name"]: column["type"] for column in inspector.get_columns(table)}
        for field in fields:
            if isinstance(columns[field], JSONB):
                op.alter_column(table, field, type_=sa.JSON(), postgresql_using=f"{field}::json")

    for table, name, fields in (
        ("finding", "ix_finding_objective_analysis", ["objective_id", "analysis_version"]),
        ("finding_selection", "ix_finding_selection_selection_id", ["selection_id"]),
        ("finding_comparison_group", "ix_finding_comparison_group_group_id", ["group_id"]),
    ):
        indexes = {idx["name"]: idx for idx in inspector.get_indexes(table)}
        if name not in indexes:
            op.create_index(name, table, fields)
        elif indexes[name]["column_names"] != fields:
            raise RuntimeError(f"Review conflicting index {name}")
        if table == "finding" and "ix_finding_objective_id" in indexes:
            previous = indexes["ix_finding_objective_id"]
            if previous["unique"] or previous["column_names"] != ["objective_id"]:
                raise RuntimeError("Review the historical Finding index")
            op.drop_index("ix_finding_objective_id", table_name=table)


def downgrade() -> None:
    # Both forms are valid at 0129. Keep the archive and compatible indexes.
    pass
