from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel
from sqlalchemy import select

from agent_core.runtime.model import ModelTurn
from agent_core.runtime.task_execution import AgentTaskExecution
from agent_core.domain.models import Operation
from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.tools.registry import CapabilityRegistry, ToolExecutionContext, ToolSpec
from agent_core.domain.chat import ChatToolResult, ToolResultStatus
from infra.persistence.postgres.models.chat import AgentOperationORM, AgentTaskORM
from infra.persistence.postgres.models.conversation import MessageORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from infra.persistence.postgres.models.work_item import WorkItemORM


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class ExecutionInterrupted(RuntimeError):
    pass


class InterruptingTaskRepository(AgentTaskRepository):
    interrupted = False

    async def write_checkpoint_bundle(self, **kwargs):
        revision = await super().write_checkpoint_bundle(**kwargs)
        if not self.interrupted and (kwargs["operation"] or {}).get("status") == "succeeded":
            self.interrupted = True
            raise ExecutionInterrupted()
        return revision


async def test_research_task_recovery_reuses_operation(
    postgres_session_factory, identity_subjects, monkeypatch
):
    owner = await identity_subjects.create_subject(email="research-recovery@example.test")
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="research-recovery-workspace",
                owner_user_id=owner["user_id"],
                name="Research Recovery",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            WorkItemORM(
                work_item_id="research-recovery-item",
                workspace_id="research-recovery-workspace",
                title="Recover a research task",
                kind="workspace_analysis",
                status="active",
                current_stage="discovering_objectives",
                document_ids=["paper-a"],
            )
        )

    repository = InterruptingTaskRepository()
    async with postgres_session_factory.begin() as db:
        await repository.insert_research_task(
            db,
            task_id="research-recovery-task",
            work_item_id="research-recovery-item",
            work_item_revision=0,
            stage="discovering_objectives",
            action="discover_candidates",
            user_id=owner["user_id"],
        )

    operation = Operation(
        "research-recovery-operation",
        "research-recovery-task",
        "read_source",
        "a" * 64,
        "requested",
        arguments={"source_ref": "methods"},
        tool_call_id="research-recovery-call",
    )
    assert await repository.save_checkpoint(
        task_id="research-recovery-task",
        expected_revision=0,
        checkpoint={"operations": [asdict(operation)], "steps": [], "messages": []},
        status="running",
    ) == 1

    attempts = 0

    class ReadSourceArguments(BaseModel):
        source_ref: str

    async def read_source(context: ToolExecutionContext, arguments: BaseModel):
        nonlocal attempts
        attempts += 1
        assert context.user_id == owner["user_id"]
        assert context.workspace_id == "research-recovery-workspace"
        assert ReadSourceArguments.model_validate(arguments).source_ref == "methods"
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "research-recovery-call",
            status=ToolResultStatus.SUCCEEDED,
            data={"hold_time_minutes": 30},
        )

    registry = CapabilityRegistry((ToolSpec(
        name="read_source",
        description="Read one Source.",
        input_model=ReadSourceArguments,
        handler=read_source,
    ),))

    async def respond(self, context, operations, *, context_state=None, **kwargs):
        assert context.work_item_id == "research-recovery-item"
        assert operations[0].result["data"] == {"hold_time_minutes": 30}
        return ModelTurn(content="The Source reports a 30-minute hold."), "fixture", context_state

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)
    with pytest.raises(ExecutionInterrupted):
        await AgentTaskExecution(repository, registry).run_task(
            task_id="research-recovery-task",
            user_id=owner["user_id"],
        )
    assert attempts == 1

    assert await AgentTaskExecution(repository, registry).run_task(
        task_id="research-recovery-task",
        user_id=owner["user_id"],
    ) == "completed"
    assert attempts == 1

    async with postgres_session_factory() as db:
        task = await db.get(AgentTaskORM, "research-recovery-task")
        operations = (await db.scalars(select(AgentOperationORM).where(
            AgentOperationORM.task_id == "research-recovery-task",
            AgentOperationORM.status == "succeeded",
        ))).all()
        messages = (await db.scalars(select(MessageORM).where(
            MessageORM.produced_by_task_id == "research-recovery-task",
        ))).all()

    assert task is not None and task.status == "completed"
    assert task.final_message_id is None
    assert len(operations) == 1
    assert messages == []

    events = [
        event
        async for event in AgentTaskExecution(repository, registry).stream_research_task(
            work_item_id="research-recovery-item",
            task_id="research-recovery-task",
            user_id=owner["user_id"],
            after_revision=0,
        )
    ]
    assert events[0]["event"] == "task.snapshot"
    assert events[0]["sequence"] == 0
    assert events[0]["status"] == "completed"
    assert events[0]["checkpoint_revision"] > 0
    assert events[0]["permission_mode"] == "auto"
    assert events[0]["permission_revision"] == 1
    assert len(events[0]["operations"]) == 1
    assert events[0]["operations"][0]["effective_permission_mode"] is None
    assert events[0]["operations"][0]["authorization_revision"] is None
    assert len(events) == 1
