from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
from infra.persistence.postgres.models.workspace import DocumentORM, WorkspaceORM
from infra.persistence.postgres.models.objective import ObjectiveResearchORM
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from agent_core.repositories.agent_task_repository import (
    TaskNotFound,
    AgentTaskRepository,
)
from conversation.application.conversation_service import ConversationService
from conversation.repositories.conversation_repository import ConversationRepository
from research.repositories.work_item_repository import WorkItemRepository
from research.discovery.repositories.discovery_repository import DiscoveryRepository


def _document(document_id: str, order: int) -> DocumentORM:
    now = datetime.now(UTC)
    return DocumentORM(
        document_id=document_id,
        workspace_id="ws",
        filename=document_id,
        storage_key=document_id,
        sha256=f"{order:064x}",
        size_bytes=1,
        status="stored",
        document_order=order,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def workspaces(postgres_session_factory):
    async def prepare() -> None:
        now = datetime.now(UTC)
        async with postgres_session_factory() as db, db.begin():
            db.add_all(
                [
                    WorkspaceORM(
                        workspace_id="ws",
                        owner_user_id="owner",
                        name="Research",
                        status="active",
                        created_at=now,
                        updated_at=now,
                    ),
                    WorkspaceORM(
                        workspace_id="empty",
                        owner_user_id="owner",
                        name="Empty",
                        status="active",
                        created_at=now,
                        updated_at=now,
                    ),
                ]
            )
            await db.flush()
            db.add_all([_document("A", 1), _document("B", 2)])

    asyncio.run(prepare())
    return postgres_session_factory


def test_accept_reopen_and_scope_reuse(workspaces) -> None:
    async def check() -> None:
        repository = WorkItemRepository()
        first, second = await asyncio.gather(
            repository.accept(
                workspace_id="ws",
                user_id="owner",
                title="First",
                document_ids=["B", "A"],
            ),
            repository.accept(
                workspace_id="ws",
                user_id="owner",
                title="Second",
                document_ids=["A", "B", "A"],
            ),
        )
        assert first == second
        assert first.document_ids == ("A", "B")

        assert (
            await repository.accept(
                workspace_id="ws",
                user_id="owner",
                title="All",
                document_ids=[],
            )
            == first
        )

        with pytest.raises(ResourceNotFoundException):
            await repository.accept(
                workspace_id="ws",
                user_id="owner",
                title="Missing",
                document_ids=["A", "missing"],
            )
        with pytest.raises(RequestInvalidException):
            await repository.accept(
                workspace_id="empty",
                user_id="owner",
                title="Empty",
                document_ids=[],
            )
        with pytest.raises(ResourceNotFoundException):
            await repository.reopen(work_item_id=first.work_item_id, user_id="other")

        async with workspaces() as db, db.begin():
            assert await db.scalar(select(func.count()).select_from(WorkItemORM)) == 1
            stored = await db.scalar(
                select(WorkItemORM).where(
                    WorkItemORM.work_item_id == first.work_item_id
                )
            )
            assert stored is not None
            assert stored.objective_id is None
            assert stored.input_revision_ids == []
            assert stored.output_revision_ids == []
            assert stored.revision == 0
            db.add(_document("C", 3))
            await db.execute(
                update(WorkItemORM)
                .where(WorkItemORM.work_item_id == first.work_item_id)
                .values(status="completed")
            )

        assert (
            await repository.reopen(work_item_id=first.work_item_id, user_id="owner")
            == first
        )
        again = await repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Repeat",
            document_ids=["A", "B"],
        )
        assert again.work_item_id != first.work_item_id

    asyncio.run(check())


def test_http_accept_and_reopen(workspaces):
    from fastapi.testclient import TestClient
    from main import create_app
    from tests.support.identity import subjects

    owner = asyncio.run(subjects.issue_session(email="owner@example.test"))

    async def assign_owner():
        async with workspaces.begin() as db:
            await db.execute(
                update(WorkspaceORM)
                .where(WorkspaceORM.workspace_id == "ws")
                .values(owner_user_id=owner["user"]["user_id"])
            )

    asyncio.run(assign_owner())
    client = TestClient(create_app())
    try:
        url = "/api/v1/workspaces/ws/research-work-items"
        assert client.post(url, json={"title": "Compare"}).status_code == 401
        client.cookies.set("lens_session", owner["session_id"])
        response = client.post(url, json={"title": " Compare "}).json()
        assert response["code"] == 200
        scope = response["data"]
        assert scope == {
            "work_item_id": scope["work_item_id"],
            "workspace_id": "ws",
            "title": "Compare",
            "kind": "workspace_analysis",
            "current_stage": "discovering_objectives",
            "document_ids": ["A", "B"],
        }
        assert (
            client.post(
                url, json={"title": "Retry", "document_ids": ["B", "A"]}
            ).json()["data"]
            == scope
        )

        async def upload_another():
            async with workspaces.begin() as db:
                db.add(_document("C", 3))

        asyncio.run(upload_another())
        detail = f"/api/v1/research-work-items/{scope['work_item_id']}"
        detail_data = client.get(detail).json()["data"]
        assert detail_data == {
            **scope,
            "status": "active",
            "timeline_id": None,
            "objective_id": None,
            "parent_work_item_id": None,
            "input_revision_ids": [],
            "output_revision_ids": [],
            "task_ids": [],
            "requires_user_confirmation": False,
            "blocked_reason": None,
            "revision": 0,
        }
        client.cookies.set("lens_session", "fixture:other@example.test")
        assert (
            client.get(detail).json()["data"]["code"] == "research_work_item_not_found"
        )
        assert (
            client.post(url, json={"title": "Other"}).json()["data"]["code"]
            == "workspace_not_found"
        )
    finally:
        client.close()


def test_research_task_identity_and_owner_scope(workspaces) -> None:
    async def check() -> None:
        work_item_repository = WorkItemRepository()
        task_repository = AgentTaskRepository()
        item = await work_item_repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Research",
            document_ids=["A", "B"],
        )

        async with workspaces() as db, db.begin():
            await task_repository.insert_research_task(
                db,
                task_id="task_research_1",
                work_item_id=item.work_item_id,
                work_item_revision=0,
                stage="discovering_objectives",
                action="discover_candidates",
                user_id="owner",
            )

        record = await task_repository.load_research_for_execution(
            task_id="task_research_1", user_id="owner"
        )
        assert record.work_item_id == item.work_item_id
        assert record.work_item_revision == 0
        assert record.workspace_id == "ws"
        assert record.stage == "discovering_objectives"
        assert record.action == "discover_candidates"
        assert record.checkpoint == {}

        snapshot = await task_repository.read_research_task(
            work_item_id=item.work_item_id,
            task_id="task_research_1",
            user_id="owner",
        )
        assert snapshot["status"] == "accepted"
        assert snapshot["checkpoint_revision"] == 0
        assert snapshot["operations"] == []

        with pytest.raises(TaskNotFound):
            await task_repository.load_research_for_execution(
                task_id="task_research_1", user_id="other"
            )
        with pytest.raises(TaskNotFound):
            await task_repository.read_research_task(
                work_item_id=item.work_item_id,
                task_id="task_research_1",
                user_id="other",
            )

        # Timeline actions and retries can share a Research revision. The Task
        # identity itself still cannot be inserted twice.
        async with workspaces() as db, db.begin():
            await task_repository.insert_research_task(
                db,
                task_id="task_research_2",
                work_item_id=item.work_item_id,
                work_item_revision=0,
                stage="discovering_objectives",
                action="timeline_message",
                user_id="owner",
            )
        detail = await work_item_repository.read_detail(
            work_item_id=item.work_item_id, user_id="owner"
        )
        assert detail.task_ids == ("task_research_1", "task_research_2")
        with pytest.raises(IntegrityError):
            async with workspaces() as db, db.begin():
                await task_repository.insert_research_task(
                    db,
                    task_id="task_research_2",
                    work_item_id=item.work_item_id,
                    work_item_revision=0,
                    stage="discovering_objectives",
                    action="retry_discovery",
                    user_id="owner",
                )

    asyncio.run(check())


def test_stage_commit_records_revision_lineage(workspaces) -> None:
    async def check() -> None:
        work_item_repository = WorkItemRepository()
        task_repository = AgentTaskRepository()
        item = await work_item_repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Research",
            document_ids=["A", "B"],
        )

        async with workspaces() as db, db.begin():
            await task_repository.insert_research_task(
                db,
                task_id="task_stage_1",
                work_item_id=item.work_item_id,
                work_item_revision=0,
                stage="discovering_objectives",
                action="discover_candidates",
                user_id="owner",
            )
            await db.execute(
                update(AgentTaskORM)
                .where(AgentTaskORM.task_id == "task_stage_1")
                .values(status="completed")
            )

        detail = await work_item_repository.commit_stage(
            work_item_id=item.work_item_id,
            user_id="owner",
            task_id="task_stage_1",
            expected_revision=0,
            output_revisions=(("objective", "objective_1"),),
            next_stage="discovering_objectives",
        )
        assert detail.revision == 1
        assert detail.current_stage == "discovering_objectives"
        assert detail.output_revision_ids == ("objective_1",)
        assert detail.task_ids == ("task_stage_1",)

        with pytest.raises(ResourceConflictException):
            await work_item_repository.commit_stage(
                work_item_id=item.work_item_id,
                user_id="owner",
                task_id="task_stage_1",
                expected_revision=0,
                output_revisions=(("objective", "objective_2"),),
                next_stage="waiting_for_objective_selection",
            )

    asyncio.run(check())


def test_work_item_timeline_reuses_conversation_and_creates_research_tasks(
    workspaces,
) -> None:
    async def check() -> None:
        work_item_repository = WorkItemRepository()
        item = await work_item_repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Research timeline",
            document_ids=["A", "B"],
        )
        async with workspaces() as db, db.begin():
            first = await work_item_repository.ensure_timeline(
                db, work_item_id=item.work_item_id, user_id="owner"
            )
            second = await work_item_repository.ensure_timeline(
                db, work_item_id=item.work_item_id, user_id="owner"
            )
            assert first.conversation_id == second.conversation_id

        service = ConversationService(ConversationRepository(), AgentTaskRepository())
        accepted = await service.accept_work_item_message(
            work_item_id=item.work_item_id,
            user_id="owner",
            parent_message_id=None,
            content="Check whether paper C relates to this objective.",
        )

        async with workspaces() as db:
            conversation = await db.scalar(
                select(ConversationORM).where(
                    ConversationORM.work_item_id == item.work_item_id
                )
            )
            task = await db.scalar(
                select(AgentTaskORM).where(AgentTaskORM.task_id == accepted.task_id)
            )
            message = await db.scalar(
                select(MessageORM).where(
                    MessageORM.message_id == accepted.trigger_message_id
                )
            )
        assert conversation is not None
        assert task is not None
        assert task.session_id is None
        assert task.work_item_id == item.work_item_id
        assert message is not None
        assert message.conversation_id == conversation.conversation_id
        assert (
            task.checkpoint["messages"][0]["message_id"] == accepted.trigger_message_id
        )
        timeline_messages = await work_item_repository.read_timeline_messages(
            work_item_id=item.work_item_id,
            user_id="owner",
        )
        assert tuple(item.message_id for item in timeline_messages) == (
            accepted.trigger_message_id,
        )

    asyncio.run(check())


def test_discovery_results_read_parent_objectives_and_child_work_items(
    workspaces,
) -> None:
    async def check() -> None:
        work_item_repository = WorkItemRepository()
        parent = await work_item_repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Discovery",
            document_ids=["A", "B"],
        )
        now = datetime.now(UTC)
        async with workspaces() as db, db.begin():
            parent_row = await db.scalar(
                select(WorkItemORM).where(
                    WorkItemORM.work_item_id == parent.work_item_id
                )
            )
            assert parent_row is not None
            parent_row.current_stage = "objectives_created"
            parent_row.revision = 1
            db.add(
                ObjectiveResearchORM(
                    workspace_id="ws",
                    objective_id="objective-1",
                    rank=1,
                    origin="system_discovered",
                    payload={
                        "question": "Does power affect porosity?",
                        "source_relationship_ids": ["relationship-1"],
                    },
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                WorkItemORM(
                    work_item_id="research-child-1",
                    workspace_id="ws",
                    title="Does power affect porosity?",
                    kind="objective_research",
                    status="active",
                    current_stage="defining_scope",
                    objective_id="objective-1",
                    parent_work_item_id=parent.work_item_id,
                    document_ids=["A", "B"],
                    input_revision_ids=[],
                    output_revision_ids=[],
                    requires_user_confirmation=False,
                    revision=0,
                )
            )

        result = await DiscoveryRepository().read_discovery_results(
            work_item_id=parent.work_item_id,
            user_id="owner",
        )
        assert result.revision == 1
        assert len(result.objectives) == 1
        assert result.objectives[0].objective_id == "objective-1"
        assert result.objectives[0].child_work_item_id == "research-child-1"
        assert result.objectives[0].source_relationship_ids == ("relationship-1",)

        with pytest.raises(ResourceNotFoundException):
            await DiscoveryRepository().read_discovery_results(
                work_item_id=parent.work_item_id,
                user_id="other",
            )

    asyncio.run(check())
