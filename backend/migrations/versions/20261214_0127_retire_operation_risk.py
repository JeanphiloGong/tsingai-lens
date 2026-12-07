"""Retire the duplicated Operation risk field."""

from alembic import op


revision = "20261214_0127"
down_revision = "20261214_0126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Checkpoint operations are the live recovery projection. Remove only the
    # retired field while preserving operation order and every other payload.
    op.execute(
        """
        UPDATE agent_tasks AS task
        SET checkpoint = jsonb_set(
            task.checkpoint,
            '{operations}',
            (
                SELECT jsonb_agg(
                    CASE
                        WHEN jsonb_typeof(entry.item) = 'object'
                        THEN entry.item - 'risk'
                        ELSE entry.item
                    END
                    ORDER BY entry.position
                )
                FROM jsonb_array_elements(task.checkpoint->'operations')
                     WITH ORDINALITY AS entry(item, position)
            )
        )
        WHERE jsonb_typeof(task.checkpoint->'operations') = 'array'
          AND task.checkpoint @? '$.operations[*].risk'
        """
    )
    op.drop_column("agent_operations", "risk")


def downgrade() -> None:
    raise RuntimeError(
        "Operation risk retirement is irreversible; restore the pre-migration database backup."
    )
