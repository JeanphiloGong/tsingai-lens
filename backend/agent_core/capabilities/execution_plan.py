"""Runtime-owned execution-plan capability."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_core.domain.chat import ChatToolResult, ToolResultStatus
from agent_core.tools.registry import ToolExecutionContext, ToolSpec


ExecutionPlanStatus = Literal[
    "in_progress",
    "completed",
    "awaiting_approval",
    "waiting_for_clarification",
    "scientific_refusal",
    "permission_denied",
    "stalled",
    "technical_failure",
    "resource_limited",
]
StepStatus = Literal["pending", "in_progress", "completed", "blocked"]


class ExecutionPlanStepInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    step_id: str = Field(min_length=1, max_length=128)
    action: str = Field(min_length=1, max_length=240)
    status: StepStatus


class UpdateExecutionPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    plan_id: str = Field(min_length=1, max_length=128)
    plan_version: int = Field(ge=1, le=2**53 - 1, strict=True)
    status: ExecutionPlanStatus
    request: str | None = Field(default=None, min_length=1, max_length=512)
    model_status: str | None = Field(default=None, min_length=1, max_length=512)
    explanation: str | None = Field(default=None, min_length=1, max_length=512)
    blocking_reason: str | None = Field(default=None, min_length=1, max_length=512)
    steps: list[ExecutionPlanStepInput] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_step_invariants(self) -> "UpdateExecutionPlanInput":
        step_ids = [step.step_id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("execution plan step IDs must be unique")
        if sum(step.status == "in_progress" for step in self.steps) > 1:
            raise ValueError("execution plan may have at most one in_progress step")
        return self


class UpdateExecutionPlanCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="update_execution_plan",
            description=(
                "Persist the observable execution plan for the current research request. "
                "Use short researcher-facing steps and keep the plan operational, separate "
                "from scientific evidence."
            ),
            input_model=UpdateExecutionPlanInput,
            handler=self.execute,
        )

    async def execute(
        self, context: ToolExecutionContext, arguments: UpdateExecutionPlanInput
    ) -> ChatToolResult:
        plan = arguments.model_dump(exclude_none=True)
        return ChatToolResult(
            tool_call_id=context.tool_call_id or context.operation_id,
            status=ToolResultStatus.SUCCEEDED,
            data={"plan_version": arguments.plan_version, "plan": plan},
        )


__all__ = [
    "ExecutionPlanStepInput",
    "ExecutionPlanStatus",
    "StepStatus",
    "UpdateExecutionPlanCapability",
    "UpdateExecutionPlanInput",
]
