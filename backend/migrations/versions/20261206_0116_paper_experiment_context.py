"""Allow source-grounded study context interpretations."""

from alembic import op
from sqlalchemy import inspect


revision = "20261206_0116"
down_revision = "20261205_0115"
branch_labels = None
depends_on = None


_KIND_CHECK = (
    "kind IN ('result_summary', 'study_aim', 'study_context', "
    "'hypothesis', 'mechanism_hypothesis', 'limitation')"
)


def upgrade() -> None:
    # 0066 was also deployed with the naming convention applied twice.
    # PostgreSQL stores the resulting truncated, hash-suffixed identifier.
    names = {c["name"] for c in inspect(op.get_bind()).get_check_constraints(
        "reported_interpretation"
    )} & {
        "ck_reported_interpretation_kind_valid",
        "ck_reported_interpretation_ck_reported_interpretation_k_875b",
    }
    if len(names) != 1:
        raise RuntimeError("Review the reported interpretation kind constraint")
    op.drop_constraint(
        op.f(names.pop()),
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
