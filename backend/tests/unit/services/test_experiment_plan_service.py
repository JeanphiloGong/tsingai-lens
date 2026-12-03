from __future__ import annotations

import pytest
from application.goal import experiment_plan_service
from application.goal.experiment_plan_service import ExperimentPlanNotFoundError
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _structured_plan(hypothesis: str) -> dict:
    return {
        "hypothesis": hypothesis,
        "variables": [
            {
                "name": "build-plate preheating temperature",
                "role": "independent",
                "planned_values": ["expert-selected levels"],
                "basis": "expert_selection_required",
                "basis_selection_ids": [],
            },
            {
                "name": "elongation",
                "role": "response",
                "planned_values": ["measured value"],
                "basis": "proposed_for_validation",
                "basis_selection_ids": [],
            },
        ],
        "controls": ["Include a reference condition."],
        "fixed_conditions": ["Hold alloy state fixed."],
        "measurements": ["Measure elongation and microstructure."],
        "replication": "Use independent builds.",
        "analysis_method": "Estimate the response with uncertainty.",
        "acceptance_criteria": ["Direction repeats across builds."],
        "feasibility_checks": ["Verify thermal stability."],
        "safety_considerations": ["Review hot-surface controls."],
        "limitations": ["Exact levels require expert selection."],
    }


async def test_manual_plan_creation_has_no_chat_provenance(
    *, postgres_session_factory
) -> None:

    draft = await experiment_plan_service.create_plan(
        workspace_id="col_1",
        objective_id="objective_1",
        title="Manual validation plan",
        content="Expert-authored plan.",
        structured_plan={
            "hypothesis": "Laser power changes porosity.",
            "variables": [
                {
                    "name": "laser power",
                    "role": "independent",
                    "planned_values": ["expert-selected levels"],
                    "basis": "expert_selection_required",
                    "basis_selection_ids": [],
                }
            ],
            "controls": ["Use a reference parameter set."],
            "fixed_conditions": ["Hold alloy state fixed."],
            "measurements": ["Measure porosity."],
            "replication": "Use independent builds.",
            "analysis_method": "Estimate the response with uncertainty.",
            "acceptance_criteria": ["Replicates agree within the declared limit."],
            "feasibility_checks": ["Confirm stable laser delivery."],
            "safety_considerations": ["Apply powder-handling controls."],
            "limitations": ["Exact levels require expert selection."],
        },
        created_by="expert-a",
    )

    assert draft.status == "draft"
    assert draft.source_message_id is None
    assert draft.source_links == ()
    assert draft.metadata == {"source": "manual"}
    assert draft.plan_version == 1
    assert draft.parent_plan_id is None
    assert draft.updated_by == "expert-a"
    assert draft.structured_plan is not None
    assert draft.structured_plan["hypothesis"] == "Laser power changes porosity."
    assert await experiment_plan_service.list_plans("col_1", "objective_1", user_id="expert-a") == (
        draft,
    )


async def test_manual_plan_revision_preserves_history_and_marks_new_leaf_ready(
    *, postgres_session_factory
) -> None:
    draft = await experiment_plan_service.create_plan(
        workspace_id="col_1",
        objective_id="objective_1",
        title="Initial",
        content="Initial plan.",
        created_by="expert-a",
    )

    updated = await experiment_plan_service.update_plan(
        workspace_id="col_1",
        objective_id="objective_1",
        plan_id=draft.plan_id,
        title="Reviewed",
        content="Reviewed plan with explicit controls.",
        status="ready_for_review",
        structured_plan=_structured_plan("Reviewed hypothesis."),
        updated_by="expert-a",
    )

    assert updated.plan_id != draft.plan_id
    assert updated.title == "Reviewed"
    assert updated.status == "ready_for_review"
    assert updated.source_message_id is None
    assert updated.plan_version == 2
    assert updated.parent_plan_id == draft.plan_id
    assert updated.updated_by == "expert-a"
    assert updated.structured_plan == _structured_plan("Reviewed hypothesis.")
    assert (
        await experiment_plan_service.read_plan(
            "col_1", "objective_1", draft.plan_id, user_id="expert-a"
        )
        == draft
    )
    assert await experiment_plan_service.list_plans("col_1", "objective_1", user_id="expert-a") == (
        updated,
    )


async def test_missing_plan_update_is_explicit(*, postgres_session_factory) -> None:
    with pytest.raises(ExperimentPlanNotFoundError):
        await experiment_plan_service.update_plan(
            workspace_id="col_1",
            objective_id="objective_1",
            plan_id="missing",
            title="Missing",
            content="Missing",
            status="draft",
            structured_plan=None,
            updated_by="expert-a",
        )


async def test_manual_plan_requires_selection_from_this_objective(postgres_session_factory):
    from exceptions import RequestInvalidException

    plan = _structured_plan("Laser power changes porosity.")
    plan["variables"][0].update(basis="literature_derived", basis_selection_ids=["missing"])
    with pytest.raises(RequestInvalidException):
        await experiment_plan_service.create_plan(
            workspace_id="col_1", objective_id="objective_1", title="Porosity",
            content="Keep other parameters fixed.", structured_plan=plan, created_by="expert-a",
        )
    assert await experiment_plan_service.list_plans("col_1", "objective_1", user_id="expert-a") == ()


@pytest.fixture(autouse=True)
async def research_records(postgres_session_factory, anyio_backend):
    from tests.support.postgres import seed_workspace, seed_objective

    await seed_workspace(postgres_session_factory, "col_1", user_id="expert-a")
    await seed_objective(postgres_session_factory, "col_1", "objective_1")
