from dataclasses import asdict

import pytest
from pydantic import ValidationError

from agent_core.context.derived import parse_execution_plan_version
from agent_core.domain.models import Operation
from agent_core.repositories.agent_task_repository import _execution_plan
from conversation.agent.controllers.schemas import TaskExecutionPlan


def _checkpoint(plan: object = None, operations: tuple[Operation, ...] = ()) -> dict[str, object]:
    return {
        "context_state": {"execution_plan": plan},
        "operations": [asdict(operation) for operation in operations],
    }


def _plan(plan_id: str, version: int, status: str = "completed") -> dict[str, object]:
    return {
        "plan_id": plan_id,
        "plan_version": version,
        "status": status,
        "steps": [{"step_id": "step", "action": "Read the Source", "status": "completed"}],
    }


def _operation(
    operation_id: str,
    plan: object,
    *,
    version: object,
    status: str = "succeeded",
) -> Operation:
    return Operation(
        operation_id=operation_id,
        task_id="task-1",
        name="update_execution_plan",
        arguments_digest="a" * 64,
        status=status,
        result={
            "status": "succeeded",
            "data": {"plan_version": version, "plan": plan},
        },
    )


def test_execution_plan_projection_keeps_only_bounded_public_fields() -> None:
    projected = _execution_plan(
        _checkpoint(
            {
                "plan_id": " plan-1 ",
                "plan_version": 2,
                "status": "resource_limited",
                "request": " Compare the saved Sources ",
                "model_status": "bounded",
                "explanation": " The run stopped before every check was complete. ",
                "blocking_reason": " budget ",
                "provider_payload": {"secret": "must-not-leak"},
                "steps": [
                    {
                        "step_id": " compare ",
                        "action": " Compare the saved Sources ",
                        "status": "in_progress",
                        "checkpoint": {"private": True},
                    }
                ],
            }
        )
    )

    assert projected == {
        "plan_id": "plan-1",
        "plan_version": 2,
        "status": "resource_limited",
        "request": "Compare the saved Sources",
        "model_status": "bounded",
        "explanation": "The run stopped before every check was complete.",
        "blocking_reason": "budget",
        "steps": [
            {
                "step_id": "compare",
                "action": "Compare the saved Sources",
                "status": "in_progress",
            }
        ],
    }


def test_execution_plan_projection_omits_malformed_plans() -> None:
    invalid_plans = (
        {"plan_id": "plan-1", "plan_version": 0, "status": "completed", "steps": []},
        {"plan_id": "plan-1", "plan_version": 1, "status": "unknown", "steps": []},
        {
            "plan_id": "plan-1",
            "plan_version": 1,
            "status": "completed",
            "steps": [
                {"step_id": "read", "action": "Read", "status": "completed"},
                {"step_id": "read", "action": "Read again", "status": "completed"},
            ],
        },
        {
            "plan_id": "plan-1",
            "plan_version": 1,
            "status": "completed",
            "steps": [
                {"step_id": "read", "action": "Read", "status": "in_progress"},
                {"step_id": "compare", "action": "Compare", "status": "in_progress"},
            ],
        },
        {"plan_id": "plan-1", "plan_version": 1, "status": "completed", "steps": "bad"},
        {
            "plan_id": "plan-1",
            "plan_version": 1,
            "status": "completed",
            "steps": [{"step_id": "read", "action": "x" * 241, "status": "completed"}],
        },
    )

    assert all(_execution_plan(_checkpoint(plan)) is None for plan in invalid_plans)


def test_execution_plan_projection_uses_newest_durable_source() -> None:
    older_operation = _operation("op-v2", _plan("operation-2", 2), version="2")
    newer_context = _plan("context-3", 3)
    assert _execution_plan(_checkpoint(newer_context, (older_operation,))) == newer_context

    newer_operation = _operation("op-v4", _plan("operation-4", 4), version="4")
    stale_context = _plan("context-3", 3)
    assert _execution_plan(_checkpoint(stale_context, (newer_operation,))) == _plan(
        "operation-4", 4
    )


def test_execution_plan_projection_skips_malformed_newest_operation() -> None:
    valid = _operation("op-v2", _plan("valid-2", 2), version="2")
    malformed_newest = _operation(
        "op-v3",
        {"plan_id": "broken", "plan_version": 3, "status": "unknown", "steps": []},
        version="3",
    )
    assert _execution_plan(_checkpoint(None, (valid, malformed_newest))) == _plan("valid-2", 2)


def test_execution_plan_projection_falls_back_to_context_when_operations_are_invalid() -> None:
    invalid = _operation("op-invalid", _plan("invalid", 1), version="0")
    context = _plan("context-1", 1)
    assert _execution_plan(_checkpoint(context, (invalid,))) == context


def test_execution_plan_projection_rejects_invalid_version_encodings() -> None:
    assert all(
        parse_execution_plan_version(value) is None
        for value in (None, True, False, 0, -1, "", "-1", "1.0", "1e3", "１２", "١", "9" * 100)
    )
    assert parse_execution_plan_version(" 2 ") == 2
    assert parse_execution_plan_version("0003") == 3


def test_task_execution_plan_schema_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError):
        TaskExecutionPlan.model_validate(
            {
                "plan_id": "plan-1",
                "plan_version": 1,
                "status": "unknown",
                "steps": [],
            }
        )


def test_task_execution_plan_schema_ignores_checkpoint_only_fields() -> None:
    plan = TaskExecutionPlan.model_validate(
        {
            "plan_id": "plan-1",
            "plan_version": 1,
            "status": "completed",
            "steps": [],
            "provider_payload": {"secret": "must-not-leak"},
        }
    )

    assert "provider_payload" not in plan.model_dump()
