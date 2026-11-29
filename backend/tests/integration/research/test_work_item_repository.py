from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, update

from exceptions import RequestInvalidException, ResourceNotFoundException
from infra.persistence.postgres.models.workspace import DocumentORM, WorkspaceORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from research.repositories.work_item_repository import WorkItemRepository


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

        assert await repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="All",
            document_ids=[],
        ) == first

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

        assert await repository.reopen(
            work_item_id=first.work_item_id, user_id="owner"
        ) == first
        again = await repository.accept(
            workspace_id="ws",
            user_id="owner",
            title="Repeat",
            document_ids=["A", "B"],
        )
        assert again.work_item_id != first.work_item_id

    asyncio.run(check())
