"""Record Work Item stage revision lineage."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0108"
down_revision = "20261130_0107"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_work_item_revisions",
        sa.Column("work_item_id", sa.String(64), nullable=False),
        sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("revision_kind", sa.String(64), nullable=False),
        sa.Column("revision_id", sa.String(128), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["work_item_id"],
            ["research_work_items.work_item_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "work_item_id", "stage", "revision_kind", "revision_id", "role"
        ),
        sa.UniqueConstraint(
            "work_item_id",
            "stage",
            "revision_kind",
            "revision_id",
            "role",
            name="research_work_item_revision_identity_unique",
        ),
        sa.CheckConstraint(
            "role IN ('input', 'output')",
            name="research_work_item_revision_role_valid",
        ),
    )


def downgrade() -> None:
    op.drop_table("research_work_item_revisions")
