"""Allow source-grounded study context interpretations."""

from alembic import op


revision = "20261206_0116"
down_revision = "20261205_0115"
branch_labels = None
depends_on = None


_KIND_CHECK = (
    "kind IN ('result_summary', 'study_aim', 'study_context', "
    "'hypothesis', 'mechanism_hypothesis', 'limitation')"
)


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_reported_interpretation_kind_valid"),
        "reported_interpretation",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_reported_interpretation_kind_valid"),
        "reported_interpretation",
        _KIND_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_reported_interpretation_kind_valid"),
        "reported_interpretation",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_reported_interpretation_kind_valid"),
        "reported_interpretation",
        "kind IN ('result_summary', 'mechanism_hypothesis', 'limitation')",
    )
