"""Store document preparation execution state on the preparation aggregate."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261211_0121"
down_revision = "20261210_0120"
branch_labels = None
depends_on = None

_JSON_DOCUMENT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column(
        "document_preparations",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="stored"),
    )
    op.add_column(
        "document_preparations",
        sa.Column("current_stage", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "document_preparations",
        sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "document_preparations",
        sa.Column("progress_detail", _JSON_DOCUMENT, nullable=False, server_default=sa.text("'{}'")),
    )
    op.add_column(
        "document_preparations",
        sa.Column("errors", _JSON_DOCUMENT, nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "document_preparations",
        sa.Column("warnings", _JSON_DOCUMENT, nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "document_preparations",
        sa.Column("input_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "document_preparations",
        sa.Column("preparation_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "document_preparations",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "document_preparations",
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    for name in ("progress_detail", "errors", "warnings", "progress_percent", "status"):
        op.alter_column("document_preparations", name, server_default=None)


def downgrade() -> None:
    for name in (
        "finished_at",
        "started_at",
        "input_fingerprint",
        "preparation_fingerprint",
        "warnings",
        "errors",
        "progress_detail",
        "progress_percent",
        "current_stage",
        "status",
    ):
        op.drop_column("document_preparations", name)
