from datetime import UTC, datetime
import asyncio

import pytest
from sqlalchemy import select, update

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from research.repositories.work_item_repository import WorkItemRepository


@pytest.fixture
def paper_experiment_work_item(postgres_session_factory):
    async def prepare() -> None:
        now = datetime.now(UTC)
        async with postgres_session_factory() as db, db.begin():
            db.add(
                WorkspaceORM(
                    workspace_id="evidence-ws",
                    owner_user_id="owner",
                    name="Evidence",
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.flush()
            db.add(
                WorkItemORM(
                    work_item_id="evidence-item",
                    workspace_id="evidence-ws",
                    title="Reconstruct experiments",
                    kind="objective_research",
                    status="active",
                    current_stage="reconstructing_experiments",
                    document_ids=[],
                    input_revision_ids=[],
                    output_revision_ids=[],
                    revision=0,
                    created_at=now,
                    updated_at=now,
                )
            )

    asyncio.run(prepare())
    return postgres_session_factory


def test_completed_experiment_task_commits_work_item_revision(
    paper_experiment_work_item,
):
    async def check() -> None:
        task_repository = AgentTaskRepository()
        work_items = WorkItemRepository()
        async with paper_experiment_work_item() as db, db.begin():
            await task_repository.insert_research_task(
                db,
                task_id="evidence-task",
                work_item_id="evidence-item",
                work_item_revision=0,
                stage="reconstructing_experiments",
                action="reconstruct_experiments",
                user_id="owner",
            )
            await db.flush()
            await db.execute(
                update(AgentTaskORM)
                .where(AgentTaskORM.task_id == "evidence-task")
                .values(status="completed")
            )
            detail = await work_items.commit_task_revisions(
                db,
                work_item_id="evidence-item",
                user_id="owner",
                task_id="evidence-task",
                expected_revision=0,
                revision_ids=(("paper_experiment", "paper-a:series-1:1"),),
                next_stage="selecting_experiments",
            )

        assert detail.current_stage == "selecting_experiments"
        assert detail.output_revision_ids == ("paper-a:series-1:1",)
        async with paper_experiment_work_item() as db:
            row = await db.scalar(
                select(WorkItemORM).where(WorkItemORM.work_item_id == "evidence-item")
            )
            assert row is not None
            assert row.revision == 1

    asyncio.run(check())
