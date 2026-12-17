import pytest

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from conversation.application.conversation_service import ConversationService
from conversation.repositories.conversation_repository import ConversationRepository
from infra.persistence.postgres.models.work_item import WorkItemORM
from research.controllers.work_item_routes import research_execution
from tests.support.postgres import seed_objective, seed_workspace
from workspace.repositories.workspace_repository import WorkspaceRepo


pytestmark = pytest.mark.anyio


async def test_conversation_recovery_keeps_policy_and_new_attempts_capture_changes(
    postgres_session_factory,
):
    await seed_workspace(postgres_session_factory, "papers", user_id="owner")
    conversations = ConversationRepository()
    tasks = AgentTaskRepository()
    service = ConversationService(conversations, tasks)
    thread = await conversations.create_conversation(
        user_id="owner", workspace_id="papers"
    )
    task = await service.accept_message(
        conversation_id=thread.conversation_id,
        user_id="owner",
        parent_message_id=None,
        content="Compare the reported heat treatments.",
        source_contexts=(),
    )
    checkpoint = await tasks.save_checkpoint(
        task_id=task.task_id,
        expected_revision=0,
        checkpoint={},
        status="interrupted",
    )
    await WorkspaceRepo.update_agent_permission_policy(
        workspace_id="papers",
        owner_user_id="owner",
        mode="confirm",
        expected_revision=1,
    )
    await tasks.resume_task(
        conversation_id=thread.conversation_id,
        user_id="owner",
        task_id=task.task_id,
        expected_checkpoint_revision=checkpoint,
    )
    resumed = await tasks.load_for_execution(task_id=task.task_id, user_id="owner")
    assert (resumed.permission_mode, resumed.permission_revision) == ("auto", 1)
    assert resumed.checkpoint_revision == checkpoint + 1

    retry = await service.create_retry_task(
        conversation_id=thread.conversation_id,
        message_id=task.trigger_message_id,
        user_id="owner",
    )
    edit = await service.edit_message(
        conversation_id=thread.conversation_id,
        message_id=task.trigger_message_id,
        user_id="owner",
        content="Compare the annealing temperatures.",
        source_contexts=None,
    )
    for new_task in (retry, edit):
        context = await tasks.load_for_execution(
            task_id=new_task.task_id, user_id="owner"
        )
        assert (context.permission_mode, context.permission_revision) == ("confirm", 2)


async def test_research_stage_and_timeline_messages_snapshot_their_workspace(
    postgres_session_factory,
):
    await seed_workspace(postgres_session_factory, "papers", user_id="owner")
    await seed_objective(postgres_session_factory, "papers", "objective-1")
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkItemORM(
                work_item_id="analysis",
                workspace_id="papers",
                title="Compare heat treatments",
                kind="objective_research",
                status="active",
                current_stage="defining_scope",
                objective_id="objective-1",
                document_ids=[],
            )
        )

    await WorkspaceRepo.update_agent_permission_policy(
        workspace_id="papers",
        owner_user_id="owner",
        mode="read_only",
        expected_revision=1,
    )
    task_id, status = await research_execution.create_task(
        work_item_id="analysis",
        user_id="owner",
        expected_revision=0,
    )
    assert status == "accepted"
    await WorkspaceRepo.update_agent_permission_policy(
        workspace_id="papers",
        owner_user_id="owner",
        mode="auto",
        expected_revision=2,
    )
    tasks = AgentTaskRepository()
    conversation = ConversationService(ConversationRepository(), tasks)
    message = await conversation.accept_work_item_message(
        work_item_id="analysis",
        user_id="owner",
        parent_message_id=None,
        content="Which papers report the annealing temperature?",
    )
    assert await research_execution.create_task(
        work_item_id="analysis",
        user_id="owner",
        expected_revision=0,
    ) == (task_id, "accepted")
    first = await tasks.load_for_execution(task_id=task_id, user_id="owner")
    second = await tasks.load_for_execution(task_id=message.task_id, user_id="owner")
    assert (first.permission_mode, first.permission_revision) == ("read_only", 2)
    assert (second.permission_mode, second.permission_revision) == ("auto", 3)
    research_state = first.checkpoint["research_state"]
    assert research_state["objective_snapshot"]["objective_id"] == "objective-1"
    assert research_state["objective_snapshot"]["question"] == (
        "How does laser power affect measured porosity?"
    )
    assert research_state["seed_document_ids"] == []
    assert research_state["reading_sources"] == []
