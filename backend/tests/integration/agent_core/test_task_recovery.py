from dataclasses import asdict
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from agent_core.tools.registry import CapabilityRegistry, ToolExecutionContext, ToolSpec
from agent_core.application.agent_task_execution import AgentTaskExecution
from agent_core.domain.models import Operation
from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.application.model import ModelTurn
from agent_core.domain.chat import ChatToolResult, ToolResultStatus
from infra.persistence.postgres.models.chat import AgentOperationORM, AgentTaskORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class ExecutionInterrupted(RuntimeError):
    pass


class InterruptingTaskRepository(AgentTaskRepository):
    interrupt_after_first_bundle = True

    async def write_checkpoint_bundle(self, **kwargs):
        revision = await super().write_checkpoint_bundle(**kwargs)
        if self.interrupt_after_first_bundle and (kwargs['operation'] or {}).get('status') == 'succeeded':
            self.interrupt_after_first_bundle = False
            raise ExecutionInterrupted()
        return revision


async def test_recovery_reuses_committed_operation(
    postgres_session_factory, identity_subjects, monkeypatch
):
    owner = await identity_subjects.create_subject(email="agent-v3-owner@example.test")
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="agent-v3-workspace",
                owner_user_id=owner["user_id"],
                name="Agent V3",
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ConversationORM(
                conversation_id="agent-v3-conversation",
                user_id=owner["user_id"],
                workspace_id="agent-v3-workspace",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            MessageORM(
                message_id="agent-v3-question",
                conversation_id="agent-v3-conversation",
                role="user",
                content="Inspect Source.",
                created_at=now,
            )
        )

    repository = InterruptingTaskRepository()
    async with postgres_session_factory.begin() as db:
        await repository.insert_accepted_task(
            db,
            task_id="agent-v3-task",
            conversation_id="agent-v3-conversation",
            trigger_message_id="agent-v3-question",
            user_id=owner["user_id"],
        )

    operation = Operation(
        "agent-v3-operation",
        "agent-v3-task",
        "read_source",
        "a" * 64,
        "requested",
        arguments={"source_ref": "methods"},
        tool_call_id="agent-v3-call",
    )
    assert (
        await repository.save_checkpoint(
            task_id="agent-v3-task",
            expected_revision=0,
            checkpoint={
                "operations": [asdict(operation)],
                "steps": [],
                "messages": [],
            },
            status="running",
        )
        == 1
    )

    attempts = 0

    class ReadSourceArguments(BaseModel):
        source_ref: str

    async def read_source(
        context: ToolExecutionContext, arguments: BaseModel
    ) -> ChatToolResult:
        nonlocal attempts
        attempts += 1
        parsed = ReadSourceArguments.model_validate(arguments)
        assert context.user_id == owner["user_id"]
        assert context.workspace_id == "agent-v3-workspace"
        assert parsed.source_ref == "methods"
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "agent-v3-call",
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
    async def respond(self, context, operations, *, context_state=None, **kwargs):
        assert operations[0].result["data"] == {"hold_time_minutes": 30}
        return ModelTurn(content="The inspected Source reports a 30-minute hold."), "fixture", context_state

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)
    first = AgentTaskExecution(repository, registry)
    with pytest.raises(ExecutionInterrupted):
        await first.run_task(
            task_id="agent-v3-task",
            user_id=owner["user_id"],
        )
    assert attempts == 1

    second = AgentTaskExecution(repository, registry)
    assert (
        await second.run_task(
            task_id="agent-v3-task",
            user_id=owner["user_id"],
        )
        == "completed"
    )
    assert attempts == 1

    async with postgres_session_factory() as db:
        task = await db.get(AgentTaskORM, "agent-v3-task")
        operations = (
            await db.scalars(
                select(AgentOperationORM).where(
                    AgentOperationORM.task_id == "agent-v3-task",
                    AgentOperationORM.status == "succeeded",
                )
            )
        ).all()
        messages = (
            await db.scalars(
                select(MessageORM).where(
                    MessageORM.produced_by_task_id == "agent-v3-task",
                    MessageORM.role == "assistant",
                )
            )
        ).all()

    assert task is not None
    assert task.status == "completed"
    assert task.finished_at is not None
    assert task.final_message_id == messages[0].message_id
    assert len(operations) == 1
    assert operations[0].result is not None
    assert operations[0].result["data"] == {"hold_time_minutes": 30}
    assert len(messages) == 1
