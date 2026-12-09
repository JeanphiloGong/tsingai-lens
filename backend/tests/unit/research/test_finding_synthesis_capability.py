from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_core.tools.registry import ToolExecutionContext
from agent_core.domain.chat import ToolResultStatus
from research.agent.capabilities import finding_synthesis
from research.application.results.finding_synthesis_proposal_contract import (
    FindingSynthesisArguments,
    finding_synthesis_digest,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _arguments() -> FindingSynthesisArguments:
    return FindingSynthesisArguments.model_validate(
        {
            "syntheses": [
                {
                    "selection_keys": ["selection-a", "selection-b"],
                    "statement": "Laser power is associated with lower porosity under the reported conditions.",
                    "attribution_scope": "association_only",
                    "synthesis_status": "agreement",
                    "certainty": 0.7,
                    "limitations": ["Post-processing conditions differ."],
                }
            ]
        }
    )


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(
        user_id="user-1",
        workspace_id="workspace-1",
        task_id="task-1",
        operation_id="operation-1",
        tool_call_id="call-1",
    )


@pytest.mark.anyio
async def test_finding_synthesis_capability_returns_structured_draft() -> None:
    class EmptyTaskRepository:
        async def read_successful_results(self, **_kwargs):
            return ()

    original = finding_synthesis._task_repository
    finding_synthesis._task_repository = EmptyTaskRepository()
    try:
        result = await finding_synthesis.ProposeFindingSynthesisCapability().execute(
            _context(), _arguments()
        )
    finally:
        finding_synthesis._task_repository = original

    assert result.status is ToolResultStatus.SUCCEEDED
    assert result.data["status"] == "draft"
    assert result.data["syntheses"][0]["selection_keys"] == [
        "selection-a",
        "selection-b",
    ]
    assert len(finding_synthesis_digest(_arguments())) == 64


def test_finding_synthesis_rejects_factors_and_outcome_fields() -> None:
    payload = _arguments().model_dump(mode="json")
    payload["syntheses"][0]["factors"] = ["laser power"]
    with pytest.raises(ValidationError):
        FindingSynthesisArguments.model_validate(payload)
