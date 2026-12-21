from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent_core.runtime.task_execution import AgentTaskExecution
from agent_core.runtime.model import ModelResponseError, ModelTurn
from agent_core.repositories.agent_task_repository import TaskExecutionContext
from agent_core.tools.registry import CapabilityRegistry


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeTaskRepository:
    def __init__(self) -> None:
        self.checkpoints: list[dict[str, object]] = []

    @asynccontextmanager
    async def execution_lock(self, _task_id: str):
        yield

    async def load_for_execution(self, *, task_id: str, user_id: str) -> TaskExecutionContext:
        assert task_id == "task-1"
        assert user_id == "user-1"
        return TaskExecutionContext(
            task_id=task_id,
            conversation_id="conversation-1",
            workspace_id="workspace-1",
            permission_mode="auto",
            permission_revision=1,
            work_item_id=None,
            work_item_revision=None,
            stage=None,
            action=None,
            trigger_message_id="message-1",
            status="running",
            checkpoint_revision=0,
            checkpoint={"messages": []},
            model_connection_id="model-1",
            messages=(
                {
                    "message_id": "message-1",
                    "role": "user",
                    "content": "Read the Source.",
                    "created_at": "2026-12-05T00:00:00+00:00",
                    "source_contexts": [],
                },
            ),
        )

    async def write_checkpoint_bundle(self, **kwargs) -> int:
        self.checkpoints.append(kwargs)
        return kwargs["expected_revision"] + 1


@pytest.mark.parametrize('corrupt', [False, True])
async def test_missing_or_corrupt_local_tokenizer_fails_before_provider_io(monkeypatch, tmp_path, corrupt):
    from agent_core.context import builder
    from agent_core.runtime import task_execution

    repository = FakeTaskRepository()
    repository.record_model_failure = AsyncMock()
    execution = AgentTaskExecution(repository, CapabilityRegistry(()))
    connection = SimpleNamespace(
        connection_id="model-1", kind="chat", api_key_ciphertext=None,
        max_output_tokens=512, context_window_tokens=16_384,
    )
    monkeypatch.setattr(task_execution.ModelConnectionRepo, "read", AsyncMock(return_value=connection))
    monkeypatch.setattr(builder, "TIKTOKEN_CACHE_DIR", str(tmp_path))
    if corrupt:
        (tmp_path / builder._CL100K_CACHE_KEY).write_bytes(b"invalid")
    monkeypatch.setattr(builder.tiktoken, "get_encoding", lambda *_: pytest.fail("network fallback"))
    builder.local_context_encoding.cache_clear()
    try:
        assert await execution.run_task(task_id="task-1", user_id="user-1") == "failed"
    finally:
        builder.local_context_encoding.cache_clear()
    repository.record_model_failure.assert_awaited_once()
    failure = repository.record_model_failure.await_args.kwargs
    assert (failure["task_id"], failure["expected_revision"]) == ("task-1", 0)
    assert failure["error_code"] == "tokenizer_unavailable"
    assert failure["checkpoint"]["operations"] == []


async def test_model_transport_retry_reuses_one_turn_without_partial_text(monkeypatch):
    repository = FakeTaskRepository()
    execution = AgentTaskExecution(repository, CapabilityRegistry(()))
    attempts = 0
    delays: list[float] = []

    async def respond(self, context, operations, *, context_state=None, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ModelResponseError(
                "provider unavailable",
                reason="transient_provider_error",
                retryable=True,
            )
        return ModelTurn(content="The Source is available."), "model-1", context_state

    async def sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)
    monkeypatch.setattr("agent_core.runtime.task_execution.asyncio.sleep", sleep)

    assert await execution.run_task(task_id="task-1", user_id="user-1") == "completed"
    assert attempts == 3
    assert delays == [0.25, 0.5]
    assert len(repository.checkpoints) == 1


async def test_provider_timeout_uses_one_forced_operation_projection_retry(monkeypatch):
    repository = FakeTaskRepository()
    projection_modes: list[bool] = []
    execution = AgentTaskExecution(
        repository,
        CapabilityRegistry(()),
        operation_projector=lambda _operations, compact: tuple(),
    )
    attempts = 0

    async def respond(self, context, operations, *, context_state=None, **kwargs):
        nonlocal attempts
        attempts += 1
        projection_modes.append(kwargs["force_operation_projection"])
        if attempts == 1:
            raise ModelResponseError(
                "provider timed out",
                reason="provider_timeout",
                retryable=True,
            )
        return ModelTurn(content="The Source is available."), "model-1", context_state

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)

    assert await execution.run_task(task_id="task-1", user_id="user-1") == "completed"
    assert projection_modes == [False, True]
    assert len(repository.checkpoints) == 1
