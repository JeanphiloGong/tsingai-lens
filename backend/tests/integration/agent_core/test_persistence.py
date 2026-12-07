from datetime import UTC, datetime

import pytest
from infra.persistence.postgres.models.chat import AgentOperationORM, AgentTaskMessageORM, AgentTaskORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
from infra.persistence.postgres.models.training_data import TrainingDataJobORM
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from agent_core.repositories.agent_task_repository import (
    CheckpointConflict,
    TaskNotFound,
    AgentTaskRepository,
)


pytestmark = pytest.mark.anyio


async def test_task_checkpoint_and_bundle_persist_atomically(
    postgres_session_factory, identity_subjects
):
    owner = await identity_subjects.create_subject(email="agent-v2-owner@example.test")
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="agent-v2-workspace",
                owner_user_id=owner["user_id"],
                name="Agent V2",
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ConversationORM(
                conversation_id="agent-v2-conversation",
                user_id=owner["user_id"],
                workspace_id="agent-v2-workspace",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            MessageORM(
                message_id="agent-v2-question",
                conversation_id="agent-v2-conversation",
                role="user",
                content="Inspect the Source.",
                created_at=now,
            )
        )

    repository = AgentTaskRepository()
    async with postgres_session_factory.begin() as db:
        await repository.insert_accepted_task(
            db,
            task_id="agent-v2-task",
            conversation_id="agent-v2-conversation",
            trigger_message_id="agent-v2-question",
            user_id=owner["user_id"],
        )

    context = await repository.load_for_execution(
        task_id="agent-v2-task", user_id=owner["user_id"]
    )
    assert context.workspace_id == "agent-v2-workspace"
    assert context.checkpoint_revision == 0
    assert context.status == "accepted"

    assert (
        await repository.save_checkpoint(
            task_id="agent-v2-task",
            expected_revision=0,
            checkpoint={"next": "read"},
            status="running",
        )
        == 1
    )
    with pytest.raises(CheckpointConflict):
        await repository.save_checkpoint(
            task_id="agent-v2-task",
            expected_revision=0,
            checkpoint={"next": "again"},
            status="running",
        )

    revision = await repository.write_checkpoint_bundle(
        task_id="agent-v2-task",
        expected_revision=1,
        message={
            "message_id": "agent-v2-answer",
            "parent_message_id": "agent-v2-question",
            "role": "assistant",
            "content": "The Source is ready for inspection.",
        },
        operation={
            "operation_id": "agent-v2-operation",
            "name": "read_source",
            "arguments": {"source": "Source.pdf"},
            "arguments_digest": "a" * 64,
            "status": "succeeded",
            "risk": "read",
        },
        step={
            "step_id": "agent-v2-step",
            "sequence": 0,
            "name": "inspect_source",
            "status": "completed",
            "checkpoint": {"operation": "agent-v2-operation"},
        },
        checkpoint={"next": "finalize"},
        status="completed",
        transcript_entries=(
            {
                "entry_id": "agent-v2-entry-narration",
                "task_id": "agent-v2-task",
                "sequence": 1,
                "checkpoint_revision": 2,
                "kind": "narration",
                "model_turn_id": "agent-v2-turn",
                "text": "I will inspect the Source first.",
            },
            {
                "entry_id": "agent-v2-entry-result",
                "task_id": "agent-v2-task",
                "sequence": 2,
                "checkpoint_revision": 2,
                "kind": "tool_result",
                "operation_id": "agent-v2-operation",
                "tool_name": "read_source",
                "summary": "Source read completed",
                "artifacts": [
                    {
                        "artifact_id": "artifact-agent-v2",
                        "kind": "source",
                        "title": "Source.pdf",
                        "summary": "Source read completed",
                        "href": "/workspaces/agent-v2-workspace/documents/doc-1",
                    }
                ],
            },
        ),
    )
    assert revision == 2

    saved = await repository.read_task(
        conversation_id="agent-v2-conversation",
        task_id="agent-v2-task",
        user_id=owner["user_id"],
    )
    assert saved["status"] == "completed"
    assert saved["checkpoint_revision"] == 2
    transcript = await repository.list_task_messages(
        conversation_id="agent-v2-conversation",
        task_id="agent-v2-task",
        user_id=owner["user_id"],
        after_revision=0,
    )
    assert [entry["kind"] for entry in transcript] == ["narration", "tool_result"]
    assert transcript[1]["artifacts"][0]["artifact_id"] == "artifact-agent-v2"
    assert await repository.list_task_messages(
        conversation_id="agent-v2-conversation",
        task_id="agent-v2-task",
        user_id=owner["user_id"],
        after_revision=2,
    ) == ()
    async with postgres_session_factory() as db:
        entries = (
            await db.scalars(
                select(AgentTaskMessageORM)
                .where(AgentTaskMessageORM.task_id == "agent-v2-task")
                .order_by(AgentTaskMessageORM.sequence)
            )
        ).all()
        jobs = (
            await db.scalars(
                select(TrainingDataJobORM).where(
                    TrainingDataJobORM.task_id == "agent-v2-task"
                )
            )
        ).all()
    assert [entry.kind for entry in entries] == ["narration", "tool_result"]
    assert [entry.sequence for entry in entries] == [1, 2]
    assert entries[0].checkpoint_revision == 2
    assert entries[1].operation_id == "agent-v2-operation"
    assert entries[1].artifacts[0]["artifact_id"] == "artifact-agent-v2"
    assert len(jobs) == 1
    assert jobs[0].output_id == "agent-v2-answer"
    assert jobs[0].status == "queued"
    with pytest.raises(TaskNotFound):
        await repository.read_task(
            conversation_id="agent-v2-conversation",
            task_id="agent-v2-task",
            user_id="another-user",
        )


async def test_transcript_constraint_rolls_back_operation_and_checkpoint(
    postgres_session_factory, identity_subjects
):
    owner = await identity_subjects.create_subject(email="agent-v1-rollback@example.test")
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="agent-v1-rollback-workspace",
                owner_user_id=owner["user_id"],
                name="Agent V1 rollback",
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ConversationORM(
                conversation_id="agent-v1-rollback-conversation",
                user_id=owner["user_id"],
                workspace_id="agent-v1-rollback-workspace",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            MessageORM(
                message_id="agent-v1-rollback-question",
                conversation_id="agent-v1-rollback-conversation",
                role="user",
                content="Inspect the Source.",
                created_at=now,
            )
        )

    repository = AgentTaskRepository()
    async with postgres_session_factory.begin() as db:
        await repository.insert_accepted_task(
            db,
            task_id="agent-v1-rollback-task",
            conversation_id="agent-v1-rollback-conversation",
            trigger_message_id="agent-v1-rollback-question",
            user_id=owner["user_id"],
        )

    with pytest.raises(IntegrityError):
        await repository.write_checkpoint_bundle(
            task_id="agent-v1-rollback-task",
            expected_revision=0,
            message=None,
            operation={
                "operation_id": "agent-v1-rollback-operation",
                "name": "read_source",
                "arguments": {"source": "Source.pdf"},
                "arguments_digest": "b" * 64,
                "status": "requested",
                "risk": "read",
            },
            step={
                "step_id": "agent-v1-rollback-step",
                "sequence": 0,
                "name": "inspect_source",
                "status": "running",
                "checkpoint": {},
            },
            checkpoint={"next": "read"},
            status="running",
            transcript_entries=(
                {
                    "entry_id": "agent-v1-duplicate-one",
                    "task_id": "agent-v1-rollback-task",
                    "sequence": 1,
                    "checkpoint_revision": 1,
                    "kind": "tool_use",
                    "operation_id": "agent-v1-rollback-operation",
                },
                {
                    "entry_id": "agent-v1-duplicate-two",
                    "task_id": "agent-v1-rollback-task",
                    "sequence": 1,
                    "checkpoint_revision": 1,
                    "kind": "tool_result",
                    "operation_id": "agent-v1-rollback-operation",
                },
            ),
        )

    saved = await repository.read_task(
        conversation_id="agent-v1-rollback-conversation",
        task_id="agent-v1-rollback-task",
        user_id=owner["user_id"],
    )
    assert saved["status"] == "accepted"
    assert saved["checkpoint_revision"] == 0
    async with postgres_session_factory() as db:
        assert (
            await db.scalar(
                select(AgentOperationORM).where(
                    AgentOperationORM.operation_id == "agent-v1-rollback-operation"
                )
            )
            is None
        )
        assert (
            await db.scalar(
                select(AgentTaskMessageORM).where(
                    AgentTaskMessageORM.task_id == "agent-v1-rollback-task"
                )
            )
            is None
        )
