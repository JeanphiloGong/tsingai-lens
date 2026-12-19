import pytest
from pydantic import ValidationError

from agent_core.capabilities.execution_plan import (
    UpdateExecutionPlanCapability,
    UpdateExecutionPlanInput,
)
from agent_core.context.derived import derive_execution_plan
from agent_core.domain.models import AgentTask, Operation
from agent_core.runtime.model import ModelToolCall, ModelTurn
from agent_core.runtime.runner import DurableRunner, RunnerState
from agent_core.tools.registry import CapabilityRegistry, ToolExecutionContext


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_update_execution_plan_schema_rejects_oversized_or_extra_input() -> None:
    with pytest.raises(ValidationError):
        UpdateExecutionPlanInput.model_validate(
            {
                "plan_id": "plan-1",
                "plan_version": 1,
                "status": "in_progress",
                "steps": [],
                "provider_payload": {"secret": "must-not-leak"},
            }
        )
    with pytest.raises(ValidationError):
        UpdateExecutionPlanInput.model_validate(
            {
                "plan_id": "plan-1",
                "plan_version": 1,
                "status": "in_progress",
                "steps": [{"step_id": "x", "action": "x" * 241, "status": "pending"}],
            }
        )
    with pytest.raises(ValidationError):
        UpdateExecutionPlanInput.model_validate(
            {
                "plan_id": "plan-1",
                "plan_version": 1,
                "status": "in_progress",
                "steps": [
                    {"step_id": "duplicate", "action": "Read", "status": "pending"},
                    {"step_id": "duplicate", "action": "Compare", "status": "completed"},
                ],
            }
        )
    with pytest.raises(ValidationError):
        UpdateExecutionPlanInput.model_validate(
            {
                "plan_id": "plan-1",
                "plan_version": 1,
                "status": "in_progress",
                "steps": [
                    {"step_id": "read", "action": "Read", "status": "in_progress"},
                    {"step_id": "compare", "action": "Compare", "status": "in_progress"},
                ],
            }
        )


@pytest.mark.anyio
async def test_update_execution_plan_runs_through_durable_runner() -> None:
    capability = UpdateExecutionPlanCapability()
    saved: list[RunnerState] = []

    async def checkpoint(state: RunnerState) -> None:
        saved.append(state)

    calls = 0

    async def respond(_operations):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelTurn(
                tool_calls=(
                    ModelToolCall(
                        "update_execution_plan",
                        {
                            "plan_id": "plan-runner",
                            "plan_version": 1,
                            "status": "in_progress",
                            "steps": [
                                {
                                    "step_id": "read",
                                    "action": "Read the Source",
                                    "status": "in_progress",
                                }
                            ],
                        },
                    ),
                )
            )
        return ModelTurn(content="The plan was saved.")

    result = await DurableRunner(
        registry=CapabilityRegistry((capability.spec,)),
        checkpoint=checkpoint,
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask("task-runner", "conversation-1", "message-1", "running"),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert result.task.status == "completed"
    assert calls == 2
    plan_operation = next(
        operation for operation in result.operations if operation.name == "update_execution_plan"
    )
    assert plan_operation.status == "succeeded"
    assert plan_operation.effective_permission_mode == "auto"
    assert saved[-1].messages[-1]["content"] == "The plan was saved."


@pytest.mark.anyio
async def test_update_execution_plan_returns_derived_plan_data() -> None:
    capability = UpdateExecutionPlanCapability()
    arguments = UpdateExecutionPlanInput.model_validate(
        {
            "plan_id": "plan-1",
            "plan_version": 2,
            "status": "resource_limited",
            "request": "Compare Sources",
            "steps": [{"step_id": "compare", "action": "Compare Sources", "status": "in_progress"}],
        }
    )
    result = await capability.execute(
        ToolExecutionContext(
            user_id="user-1",
            workspace_id="workspace-1",
            task_id="task-1",
            operation_id="operation-1",
            tool_call_id="call-1",
        ),
        arguments,
    )

    operation = Operation(
        operation_id="operation-1",
        task_id="task-1",
        name="update_execution_plan",
        arguments_digest="a" * 64,
        status="succeeded",
        result={"status": "succeeded", "data": dict(result.data)},
    )
    assert derive_execution_plan((operation,)) == {
        "plan_id": "plan-1",
        "plan_version": 2,
        "status": "resource_limited",
        "request": "Compare Sources",
        "steps": [{"step_id": "compare", "action": "Compare Sources", "status": "in_progress"}],
    }
