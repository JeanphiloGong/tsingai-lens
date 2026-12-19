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
    # v0.13.21 read readiness from documents and used the profile identity
    # when available, otherwise the prepared source identity. Preserve both
    # historical payloads verbatim. No current model or parser ran here.
    bind = op.get_bind()
    if bind.scalar(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM documents d LEFT JOIN document_preparations p USING (document_id)
            WHERE d.status = 'ready' AND (
                NULLIF(p.source_fingerprint, '') IS NULL
                OR jsonb_typeof(p.artifact_json) IS DISTINCT FROM 'object'
                OR p.artifact_json #>> '{document,document_id}' IS DISTINCT FROM d.document_id
                OR p.artifact_json #>> '{document,metadata,source_fingerprint}' <> p.source_fingerprint
                OR p.profile_json->>'source_fingerprint' <> p.source_fingerprint
                OR p.profile_json->>'document_id' <> d.document_id
            )
        )
    """)):
        raise RuntimeError("Review missing or conflicting prepared document sources before cutover")
    op.execute("""
        UPDATE document_preparations p
           SET status = d.status,
               progress_percent = CASE WHEN d.status = 'ready' THEN 100 ELSE 0 END,
               preparation_fingerprint = CASE WHEN d.status = 'ready' THEN
                   COALESCE(NULLIF(p.profile_json->>'profile_fingerprint', ''), p.source_fingerprint)
               END
          FROM documents d WHERE d.document_id = p.document_id
    """)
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
