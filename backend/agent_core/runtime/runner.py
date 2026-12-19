"""Run model turns and persist each operation before advancing the Task."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from uuid import uuid4

from pydantic import ValidationError

from agent_core.context.derived import (
    normalize_execution_plan,
    parse_execution_plan_version,
    select_execution_plan,
)
from agent_core.tools.registry import CapabilityRegistry, ToolExecutionContext
from agent_core.domain.models import (
    AgentTask,
    AgentTaskMessage,
    Operation,
    TaskStep,
    digest_arguments,
)
from agent_core.runtime.model import ModelTurn
from agent_core.runtime.events import operation_activity
from agent_core.domain.chat import ChatToolResult, ToolResultStatus
from agent_core.runtime.permission_policy import PermissionDecision, resolve_permission


@dataclass(frozen=True)
class RunnerState:
    task: AgentTask
    operations: tuple[Operation, ...]
    steps: tuple[TaskStep, ...]
    messages: tuple[dict[str, object], ...]
    transcript: tuple[AgentTaskMessage, ...] = ()
    execution_plan: Mapping[str, object] | None = None


Checkpoint = Callable[[RunnerState], Awaitable[None]]
Respond = Callable[[tuple[Operation, ...]], Awaitable[ModelTurn]]


class DurableRunner:
    def __init__(self, *, registry: CapabilityRegistry, checkpoint: Checkpoint, respond: Respond) -> None:
        self.registry = registry
        self.checkpoint = checkpoint
        self.respond = respond

    async def run(
        self, state: RunnerState, *, user_id: str, workspace_id: str
    ) -> RunnerState:
        if state.task.status in {"completed", "failed", "cancelled", "approval_required"}:
            return state
        if state.task.status in {"accepted", "interrupted"}:
            state = await self._save(state, status="running")

        while True:
            pending = next(
                (item for item in state.operations if item.status in {
                    "requested", "approved", "running", "needs_reconciliation", "approval_required",
                }),
                None,
            )
            if pending is not None:
                if pending.status in {"running", "needs_reconciliation"}:
                    return await self._save(
                        state, status="interrupted",
                        operation=replace(pending, status="needs_reconciliation"),
                    )
                if pending.status == "approval_required":
                    return await self._save(state, status="approval_required")
                pending = replace(pending, status="running")
                state = await self._save(state, operation=pending)
                result = await self._execute(pending, state.task, user_id, workspace_id)
                if pending.name == "update_execution_plan":
                    result = self._validate_execution_plan_result(state, result)
                result_operation = replace(
                    pending,
                    status="failed" if result.status is ToolResultStatus.FAILED else "succeeded",
                    result=asdict(result),
                    error_code=result.error_code,
                    error_message=result.error_message,
                )
                activity = operation_activity(result_operation)
                state = await self._save(
                    state,
                    operation=result_operation,
                    transcript=AgentTaskMessage(
                        entry_id=f"entry_{uuid4().hex}",
                        task_id=state.task.task_id,
                        sequence=self._next_transcript_sequence(state),
                        checkpoint_revision=0,
                        kind=(
                            "error"
                            if result.status is ToolResultStatus.FAILED
                            else "tool_result"
                        ),
                        operation_id=result_operation.operation_id,
                        tool_call_id=result_operation.tool_call_id,
                        tool_name=result_operation.name,
                        summary=activity["summary"],
                        safe_output=activity["excerpt"],
                        output_truncated=activity["result_truncated"],
                        artifacts=tuple(activity["artifacts"]),
                    ),
                )
                continue

            if len(state.operations) >= 24:
                return await self._save(state, status="failed")
            turn = await self.respond(state.operations)
            if not turn.tool_calls:
                message_id = f"msg_{uuid4().hex}"
                return await self._save(
                    state,
                    status="completed",
                    message={
                        "message_id": message_id,
                        "role": "assistant",
                        "content": turn.content,
                        "citations": [asdict(item) for item in turn.citations],
                        "produced_by_task_id": state.task.task_id,
                    },
                    transcript=AgentTaskMessage(
                        entry_id=f"entry_{uuid4().hex}",
                        task_id=state.task.task_id,
                        sequence=self._next_transcript_sequence(state),
                        checkpoint_revision=0,
                        kind="final_message_ref",
                        message_id=message_id,
                    ),
                )
            # Persist every requested operation before running any of them.
            # Tool-turn narration belongs to the Task Transcript, while
            # Conversation receives only the eventual final answer.
            model_turn_id = f"turn_{uuid4().hex}"
            for index, call in enumerate(turn.tool_calls):
                operation_id = f"op_{uuid4().hex}"
                arguments = dict(call.arguments)
                spec = self.registry.get(call.name)
                decision = (
                    PermissionDecision("deny", "registry", "unknown_tool")
                    if spec is None
                    else resolve_permission(
                        state.task.permission_mode,
                        requires_approval=spec.requires_approval,
                    )
                )
                call_id = f"call_{uuid4().hex}"
                transcript_entries: list[AgentTaskMessage] = []
                if index == 0 and turn.content.strip():
                    transcript_entries.append(
                        AgentTaskMessage(
                            entry_id=f"entry_{uuid4().hex}",
                            task_id=state.task.task_id,
                            sequence=self._next_transcript_sequence(state),
                            checkpoint_revision=0,
                            kind="narration",
                            model_turn_id=model_turn_id,
                            text=turn.content,
                        )
                    )
                transcript_entries.append(
                    AgentTaskMessage(
                        entry_id=f"entry_{uuid4().hex}",
                        task_id=state.task.task_id,
                        sequence=self._next_transcript_sequence(
                            state, extra=len(transcript_entries)
                        ),
                        checkpoint_revision=0,
                        kind="tool_use",
                        model_turn_id=model_turn_id,
                        operation_id=operation_id,
                        tool_call_id=call_id,
                        tool_name=call.name,
                    )
                )
                if decision.decision == "deny":
                    state = await self._save(
                        state,
                        operation=Operation(
                            operation_id,
                            state.task.task_id,
                            call.name,
                            digest_arguments(arguments),
                            "rejected",
                            arguments=arguments,
                            decision_basis=decision.basis,
                            effective_permission_mode=state.task.permission_mode,
                            authorization_revision=state.task.permission_revision,
                            tool_call_id=call_id,
                            error_code=decision.error_code,
                            error_message=(
                                "The Task permission policy denied this tool."
                                if decision.error_code == "permission_denied"
                                else "Tool is not registered."
                            ),
                        ),
                        transcript=tuple(transcript_entries),
                    )
                    continue

                state = await self._save(
                    state,
                    status=(
                        "approval_required"
                        if decision.decision == "approve"
                        else state.task.status
                    ),
                    operation=Operation(
                        operation_id,
                        state.task.task_id,
                        call.name,
                        digest_arguments(arguments),
                        (
                            "approval_required"
                            if decision.decision == "approve"
                            else "requested"
                        ),
                        arguments=arguments,
                        decision_basis=decision.basis,
                        effective_permission_mode=state.task.permission_mode,
                        authorization_revision=state.task.permission_revision,
                        tool_call_id=call_id,
                    ),
                    transcript=tuple(transcript_entries),
                )
                if decision.decision == "approve":
                    return state

    @staticmethod
    def _validate_execution_plan_result(
        state: RunnerState, result: ChatToolResult
    ) -> ChatToolResult:
        if result.status is not ToolResultStatus.SUCCEEDED:
            return result
        data = result.data
        outer_version = (
            parse_execution_plan_version(data.get("plan_version"))
            if isinstance(data, Mapping)
            else None
        )
        plan = data.get("plan") if isinstance(data, Mapping) else None
        inner_version = (
            parse_execution_plan_version(plan.get("plan_version", outer_version))
            if isinstance(plan, Mapping)
            else None
        )
        normalized = (
            normalize_execution_plan(plan, fallback_version=outer_version)
            if outer_version is not None
            and inner_version == outer_version
            and isinstance(plan, Mapping)
            else None
        )
        if normalized is None:
            return ChatToolResult(
                tool_call_id=result.tool_call_id,
                status=ToolResultStatus.FAILED,
                error_code="invalid_execution_plan",
                error_message="The execution plan did not satisfy the public plan contract.",
            )
        previous = select_execution_plan(state.operations, state.execution_plan)
        if previous is not None:
            if normalized["plan_id"] != previous["plan_id"]:
                return ChatToolResult(
                    tool_call_id=result.tool_call_id,
                    status=ToolResultStatus.FAILED,
                    error_code="execution_plan_identity_changed",
                    error_message="The execution plan ID must remain stable during a Task.",
                )
            if normalized["plan_version"] <= previous["plan_version"]:
                return ChatToolResult(
                    tool_call_id=result.tool_call_id,
                    status=ToolResultStatus.FAILED,
                    error_code="execution_plan_version_not_increasing",
                    error_message="The execution plan version must increase during a Task.",
                )
        return result

    @staticmethod
    def _next_transcript_sequence(state: RunnerState, *, extra: int = 0) -> int:
        return max((item.sequence for item in state.transcript), default=0) + 1 + extra

    async def _save(
        self,
        state: RunnerState,
        *,
        status=None,
        operation: Operation | None = None,
        message: dict[str, object] | None = None,
        transcript: AgentTaskMessage | tuple[AgentTaskMessage, ...] | None = None,
    ) -> RunnerState:
        task = state.task.checkpoint(state.task.checkpoint_revision + 1)
        if status is not None and status != task.status:
            task = task.transition(status)
        operations = state.operations
        if operation is not None:
            if any(item.operation_id == operation.operation_id for item in operations):
                operations = tuple(
                    operation if item.operation_id == operation.operation_id else item
                    for item in operations
                )
            else:
                operations += (operation,)
        transcript_entries = state.transcript
        if transcript is not None:
            additions = transcript if isinstance(transcript, tuple) else (transcript,)
            transcript_entries += additions
        execution_plan = select_execution_plan(operations, state.execution_plan)
        next_state = replace(
            state,
            task=task,
            operations=operations,
            messages=state.messages + (message,) if message is not None else state.messages,
            transcript=transcript_entries,
            execution_plan=execution_plan,
        )
        await self.checkpoint(next_state)
        return next_state

    async def _execute(
        self, operation: Operation, task: AgentTask, user_id: str, workspace_id: str
    ) -> ChatToolResult:
        context = ToolExecutionContext(
            user_id=user_id, workspace_id=workspace_id, task_id=task.task_id,
            operation_id=operation.operation_id,
            tool_call_id=operation.tool_call_id or operation.operation_id,
        )
        spec = self.registry.get(operation.name)
        if spec is None:
            return ChatToolResult(
                tool_call_id=context.tool_call_id, status=ToolResultStatus.FAILED,
                error_code="unknown_tool", error_message="Tool is not registered.",
            )
        try:
            arguments = spec.input_model.model_validate(operation.arguments)
        except ValidationError as exc:
            return ChatToolResult(
                tool_call_id=context.tool_call_id, status=ToolResultStatus.FAILED,
                error_code="invalid_arguments", error_message=exc.title,
            )
        return await spec.handler(context, arguments)


__all__ = ["Checkpoint", "DurableRunner", "RunnerState"]
