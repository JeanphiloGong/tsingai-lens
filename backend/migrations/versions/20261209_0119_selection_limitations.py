"""Persist Selection limitations from Research Agent proposals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261209_0119"
down_revision = "20261208_0118"
branch_labels = None
depends_on = None

_JSON_DOCUMENT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column(
        "objective_experiment_selection",
        sa.Column(
            "limitations_json",
            _JSON_DOCUMENT,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.alter_column(
        "objective_experiment_selection",
        "limitations_json",
        server_default=None,
    )


def downgrade() -> None:
    bind = op.get_bind()
    has_values = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM objective_experiment_selection
            WHERE limitations_json <> '[]'::jsonb
            LIMIT 1
            """
        )
    ).first()
    if has_values is not None:
        raise RuntimeError("Selection limitations must be migrated before downgrade")
    op.drop_column("objective_experiment_selection", "limitations_json")
