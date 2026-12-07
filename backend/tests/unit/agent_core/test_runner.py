import pytest
from pydantic import BaseModel

from agent_core.runtime.runner import DurableRunner, RunnerState
from agent_core.tools.registry import CapabilityRegistry, ToolExecutionContext, ToolSpec
from agent_core.domain.models import AgentTask, Operation
from agent_core.runtime.model import ModelToolCall, ModelTurn
from agent_core.domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus


class ExecutionInterrupted(RuntimeError):
    pass


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_runner_reuses_committed_operation_after_checkpoint_interrupt():
    attempts = 0
    committed: RunnerState | None = None
    interrupt_after_checkpoint = True

    class ReadSourceArguments(BaseModel):
        source_ref: str

    async def read_source(
        context: ToolExecutionContext, arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal attempts
        attempts += 1
        parsed = ReadSourceArguments.model_validate(arguments)
        assert context.user_id == "user-1"
        assert context.workspace_id == "workspace-1"
        assert parsed.source_ref == "methods"
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "call-1",
            status=ToolResultStatus.SUCCEEDED,
            data={"hold_time_minutes": 30},
        )

    registry = CapabilityRegistry(
        (
            ToolSpec(
                name="read_source",
                description="Read one Source.",
                input_model=ReadSourceArguments,
                handler=read_source,
            ),
        )
    )

    async def checkpoint(state: RunnerState) -> None:
        nonlocal committed, interrupt_after_checkpoint
        committed = state
        if interrupt_after_checkpoint and state.operations[0].status == 'succeeded':
            interrupt_after_checkpoint = False
            raise ExecutionInterrupted()

    initial = RunnerState(
        task=AgentTask("task-1", "conv-1", "msg-1", "running"),
        operations=(
            Operation(
                "op-1",
                "task-1",
                "read_source",
                "a" * 64,
                "requested",
                arguments={"source_ref": "methods"},
                tool_call_id="call-1",
            ),
        ),
        steps=(),
        messages=(),
    )
    async def respond(operations):
        assert operations[0].result["data"] == {"hold_time_minutes": 30}
        return ModelTurn(content="The inspected Source reports a 30-minute hold.")

    runner = DurableRunner(registry=registry, checkpoint=checkpoint, respond=respond)
    with pytest.raises(ExecutionInterrupted):
        await runner.run(
            initial,
            user_id="user-1",
            workspace_id="workspace-1",
        )
    assert attempts == 1
    assert committed is not None

    resumed = await runner.run(
        committed,
        user_id="user-1",
        workspace_id="workspace-1",
    )
    assert resumed.task.status == "completed"
    assert attempts == 1
    assert len(
        [
            message
            for message in resumed.messages
            if message["role"] == "assistant"
        ]
    ) == 1
    assert resumed.operations[0].result is not None
    assert resumed.operations[0].result["data"] == {"hold_time_minutes": 30}


@pytest.mark.anyio
async def test_runner_records_unknown_tool_without_calling_a_handler():
    calls = 0

    class EmptyArguments(BaseModel):
        pass

    async def unexpected_handler(
        _context: ToolExecutionContext, _arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal calls
        calls += 1
        raise AssertionError("unknown tool reached a handler")

    registry = CapabilityRegistry(
        (
            ToolSpec(
                name="read_source",
                description="Read one Source.",
                input_model=EmptyArguments,
                handler=unexpected_handler,
            ),
        )
    )
    state = RunnerState(
        task=AgentTask("task-2", "conv-1", "msg-1", "running"),
        operations=(
            Operation("op-2", "task-2", "missing_tool", "b" * 64, "requested"),
        ),
        steps=(),
        messages=(),
    )
    saved: list[RunnerState] = []

    async def checkpoint(next_state: RunnerState) -> None:
        saved.append(next_state)

    async def respond(operations):
        assert operations[0].error_code == "unknown_tool"
        return ModelTurn(content="The requested tool is unavailable.")

    result = await DurableRunner(registry=registry, checkpoint=checkpoint, respond=respond).run(
        state,
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert calls == 0
    assert saved[-2].operations[0].status == "failed"
    assert saved[-2].operations[0].error_code == "unknown_tool"
    assert result.task.status == "completed"


@pytest.mark.anyio
async def test_runner_persists_one_assistant_message_for_a_multi_tool_turn():
    class ReadSourceArguments(BaseModel):
        source_ref: str

    async def read_source(
        context: ToolExecutionContext, arguments: BaseModel
    ) -> ChatToolResult:
        parsed = ReadSourceArguments.model_validate(arguments)
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "call-unknown",
            status=ToolResultStatus.SUCCEEDED,
            data={"source_ref": parsed.source_ref},
            resource_refs=(
                ChatResourceRef(
                    resource_type="source",
                    resource_id=parsed.source_ref,
                    href=f"/workspaces/workspace-1/documents/{parsed.source_ref}",
                ),
            ),
        )

    registry = CapabilityRegistry(
        (
            ToolSpec(
                name="read_source",
                description="Read one Source.",
                input_model=ReadSourceArguments,
                handler=read_source,
            ),
        )
    )
    responses = 0

    async def checkpoint(_state: RunnerState) -> None:
        return None

    async def respond(operations):
        nonlocal responses
        responses += 1
        if responses == 1:
            return ModelTurn(
                content="I will inspect both Sources first.",
                tool_calls=(
                    ModelToolCall("read_source", {"source_ref": "methods"}),
                    ModelToolCall("read_source", {"source_ref": "results"}),
                ),
            )
        assert all(operation.result for operation in operations)
        return ModelTurn(content="Both Sources were inspected.")

    result = await DurableRunner(
        registry=registry,
        checkpoint=checkpoint,
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask("task-3", "conv-1", "msg-1", "running"),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assistant_messages = [
        message for message in result.messages if message["role"] == "assistant"
    ]
    assert [message["content"] for message in assistant_messages] == [
        "Both Sources were inspected.",
    ]
    assert assistant_messages[0]["message_id"]
    assert {operation.assistant_message_id for operation in result.operations} == {None}
    assert [entry.kind for entry in result.transcript] == [
        "narration",
        "tool_use",
        "tool_use",
        "tool_result",
        "tool_result",
        "final_message_ref",
    ]
    assert result.transcript[0].text == "I will inspect both Sources first."
    result_entries = [entry for entry in result.transcript if entry.kind == "tool_result"]
    assert len(result_entries) == 2
    assert all(entry.artifacts[0]["kind"] == "source" for entry in result_entries)


@pytest.mark.anyio
async def test_runner_does_not_persist_empty_assistant_message_for_tool_turn():
    class ReadSourceArguments(BaseModel):
        source_ref: str

    async def read_source(
        context: ToolExecutionContext, arguments: BaseModel
    ) -> ChatToolResult:
        parsed = ReadSourceArguments.model_validate(arguments)
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "call-unknown",
            status=ToolResultStatus.SUCCEEDED,
            data={"source_ref": parsed.source_ref},
        )

    registry = CapabilityRegistry(
        (
            ToolSpec(
                name="read_source",
                description="Read one Source.",
                input_model=ReadSourceArguments,
                handler=read_source,
            ),
        )
    )
    responses = 0

    async def checkpoint(_state: RunnerState) -> None:
        return None

    async def respond(_operations):
        nonlocal responses
        responses += 1
        if responses == 1:
            return ModelTurn(
                tool_calls=(
                    ModelToolCall("read_source", {"source_ref": "methods"}),
                ),
            )
        return ModelTurn(content="The Source was inspected.")

    result = await DurableRunner(
        registry=registry,
        checkpoint=checkpoint,
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask("task-4", "conv-1", "msg-1", "running"),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert [
        message["content"] for message in result.messages if message["role"] == "assistant"
    ] == ["The Source was inspected."]


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "confirm", "read_only"])
async def test_runner_executes_read_tools_in_every_permission_mode(mode: str):
    calls = 0

    class EmptyArguments(BaseModel):
        pass

    async def read_tool(
        _context: ToolExecutionContext, _arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal calls
        calls += 1
        return ChatToolResult(
            tool_call_id="call-read",
            status=ToolResultStatus.SUCCEEDED,
        )

    responses = 0

    async def respond(_operations):
        nonlocal responses
        responses += 1
        if responses == 1:
            return ModelTurn(tool_calls=(ModelToolCall("read_tool", {}),))
        return ModelTurn(content="Read complete.")

    result = await DurableRunner(
        registry=CapabilityRegistry(
            (
                ToolSpec(
                    name="read_tool",
                    description="Read data.",
                    input_model=EmptyArguments,
                    handler=read_tool,
                ),
            )
        ),
        checkpoint=lambda _state: _noop_checkpoint(),
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask("task-read", "conv-1", "msg-1", "running", 0, mode, 4),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert calls == 1
    assert result.task.status == "completed"
    assert result.operations[0].decision_basis == "scope_grant"
    assert result.operations[0].effective_permission_mode == mode
    assert result.operations[0].authorization_revision == 4


async def _noop_checkpoint() -> None:
    return None


@pytest.mark.anyio
async def test_runner_auto_executes_a_write_tool():
    calls = 0

    class EmptyArguments(BaseModel):
        pass

    async def write_tool(
        _context: ToolExecutionContext, _arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal calls
        calls += 1
        return ChatToolResult(
            tool_call_id="call-write",
            status=ToolResultStatus.SUCCEEDED,
        )

    responses = 0

    async def respond(_operations):
        nonlocal responses
        responses += 1
        if responses == 1:
            return ModelTurn(tool_calls=(ModelToolCall("write_tool", {}),))
        return ModelTurn(content="Write complete.")

    result = await DurableRunner(
        registry=CapabilityRegistry(
            (
                ToolSpec(
                    name="write_tool",
                    description="Write data.",
                    input_model=EmptyArguments,
                    handler=write_tool,
                    requires_approval=True,
                ),
            )
        ),
        checkpoint=lambda _state: _noop_checkpoint(),
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask("task-auto", "conv-1", "msg-1", "running", 0, "auto", 7),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert calls == 1
    assert result.task.status == "completed"
    assert result.operations[0].status == "succeeded"
    assert result.operations[0].effective_permission_mode == "auto"
    assert result.operations[0].authorization_revision == 7


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["confirm", "read_only"])
async def test_runner_stops_or_rejects_a_write_tool_before_handler(mode: str):
    calls = 0
    responses = 0

    class EmptyArguments(BaseModel):
        pass

    async def write_tool(
        _context: ToolExecutionContext, _arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal calls
        calls += 1
        raise AssertionError("permission policy reached a write handler")

    async def respond(_operations):
        nonlocal responses
        responses += 1
        if responses > 1:
            return ModelTurn(content="The write was blocked.")
        return ModelTurn(tool_calls=(ModelToolCall("write_tool", {}),))

    result = await DurableRunner(
        registry=CapabilityRegistry(
            (
                ToolSpec(
                    name="write_tool",
                    description="Write data.",
                    input_model=EmptyArguments,
                    handler=write_tool,
                    requires_approval=True,
                ),
            )
        ),
        checkpoint=lambda _state: _noop_checkpoint(),
        respond=respond,
    ).run(
        RunnerState(
            task=AgentTask(f"task-{mode}", "conv-1", "msg-1", "running", 0, mode, 3),
            operations=(),
            steps=(),
            messages=(),
        ),
        user_id="user-1",
        workspace_id="workspace-1",
    )

    assert calls == 0
    operation = result.operations[0]
    assert operation.effective_permission_mode == mode
    assert operation.authorization_revision == 3
    if mode == "confirm":
        assert result.task.status == "approval_required"
        assert operation.status == "approval_required"
    else:
        assert result.task.status == "completed"
        assert operation.status == "rejected"
        assert operation.error_code == "permission_denied"
