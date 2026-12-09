"""Persist safe result artifacts in Agent Task transcript entries."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261210_0120"
down_revision = "20261209_0119"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_task_messages",
        sa.Column(
            "artifacts",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.alter_column("agent_task_messages", "artifacts", server_default=None)


def downgrade() -> None:
    op.drop_column("agent_task_messages", "artifacts")
