from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_core.tools.registry import ToolExecutionContext
from agent_core.domain.chat import ToolResultStatus
from research.agent.capabilities import objective_selection
from research.application.results.selection_proposal_contract import (
    SelectionProposalArguments,
    selection_proposal_digest,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _payload() -> dict[str, object]:
    return {
        "coverage": [{"document_id": "doc", "status": "selected", "reason": "Matches"}],
        "selections": [
            {
                "experiment_key": "series-1",
                "outcome": "elongation",
                "measurement_keys": ["m-ht", "m-base"],
                "comparison_keys": ["c-ht"],
                "reason": "The comparison changes heat treatment and reports elongation.",
                "limitations": ["Test temperature is not reported."],
            }
        ],
    }


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(
        user_id="user-1",
        workspace_id="workspace-1",
        task_id="task-1",
        operation_id="operation-1",
        tool_call_id="call-1",
    )


def test_observation_schema_distinguishes_screening_labels_from_measurement_keys():
    tool = objective_selection.ProposeObjectiveSelectionCapability().spec.model_schema()
    fields = tool["function"]["parameters"]["$defs"]["Observation"]["properties"]
    assert "screening.sources" in fields["source_label"]["description"]
    assert "screening is null" in fields["experiment_key"]["description"]
    assert "experiment_key" in fields["measurement_key"]["description"]
    assert "result_text" in fields["measurement_key"]["description"]


def test_selection_arguments_normalize_local_reference_order() -> None:
    arguments = SelectionProposalArguments.model_validate(_payload())

    assert arguments.selections[0].measurement_keys == ["m-base", "m-ht"]
    assert len(selection_proposal_digest(arguments)) == 64


@pytest.mark.parametrize(
    "payload",
    [
        {**_payload(), "workspace_id": "workspace-2"},
        {
            "selections": [
                {**_payload()["selections"][0], "selection_id": "sel-1"}
            ]
        },
        {
            "selections": [
                {
                    **_payload()["selections"][0],
                    "measurement_keys": [],
                    "comparison_keys": [],
                }
            ]
        },
    ],
)
def test_selection_arguments_reject_identity_or_missing_references(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        SelectionProposalArguments.model_validate(payload)


@pytest.mark.anyio
async def test_capability_returns_recoverable_proposal() -> None:
    class EmptyTaskRepository:
        async def read_successful_results(self, **_kwargs):
            return ()

    original = objective_selection._task_repository
    objective_selection._task_repository = EmptyTaskRepository()
    try:
        result = await objective_selection.ProposeObjectiveSelectionCapability().execute(
            _context(),
            SelectionProposalArguments.model_validate(_payload()),
        )
    finally:
        objective_selection._task_repository = original

    assert result.status is ToolResultStatus.SUCCEEDED
    assert result.data["status"] == "draft"
    assert result.data["selection_count"] == 1
    assert result.data["selections"][0]["experiment_key"] == "series-1"


@pytest.mark.anyio
async def test_capability_reuses_same_successful_digest() -> None:
    arguments = SelectionProposalArguments.model_validate(_payload())
    prior = {
        "data": {
            "status": "draft",
            "proposal_digest": selection_proposal_digest(arguments),
            "coverage": arguments.model_dump(mode="json")["coverage"],
            "selection_count": 1,
            "selections": arguments.model_dump(mode="json")["selections"],
        }
    }

    class PriorTaskRepository:
        async def read_successful_results(self, **_kwargs):
            return (("propose_objective_selection", prior),)

    original = objective_selection._task_repository
    objective_selection._task_repository = PriorTaskRepository()
    try:
        result = await objective_selection.ProposeObjectiveSelectionCapability().execute(
            _context(),
            arguments,
        )
    finally:
        objective_selection._task_repository = original

    assert result.status is ToolResultStatus.SUCCEEDED
    assert result.data == prior["data"]
