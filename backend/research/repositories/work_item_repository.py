"""Repository for Research Work Item intake and reopening."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select

from exceptions import RequestInvalidException, ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import DocumentORM, WorkspaceORM


@dataclass(frozen=True)
class AcceptedScope:
    work_item_id: str
    workspace_id: str
    title: str
    kind: str
    current_stage: str
    document_ids: tuple[str, ...]


def _scope(row: WorkItemORM) -> AcceptedScope:
    return AcceptedScope(
        work_item_id=row.work_item_id,
        workspace_id=row.workspace_id,
        title=row.title,
        kind=row.kind,
        current_stage=row.current_stage,
        document_ids=tuple(row.document_ids),
    )


class WorkItemRepository:
    async def accept(
        self,
        *,
        workspace_id: str,
        user_id: str,
        title: str,
        document_ids: list[str],
    ) -> AcceptedScope:
        async with database.AsyncSessionLocal() as db, db.begin():
            owner_scope = await db.scalar(
                select(WorkspaceORM.workspace_id)
                .where(
                    WorkspaceORM.workspace_id == workspace_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if owner_scope is None:
                raise ResourceNotFoundException(data={"code": "workspace_not_found"})

            requested = sorted(set(document_ids))
            documents = select(DocumentORM.document_id).where(
                DocumentORM.workspace_id == workspace_id
            )
            if requested:
                documents = documents.where(DocumentORM.document_id.in_(requested))
            selected = sorted((await db.scalars(documents)).all())
            if requested and requested != selected:
                raise ResourceNotFoundException(
                    data={"code": "research_document_not_found"}
                )
            if not selected:
                raise RequestInvalidException(
                    data={"code": "workspace_has_no_papers"}
                )

            existing = await db.scalar(
                select(WorkItemORM).where(
                    WorkItemORM.workspace_id == workspace_id,
                    WorkItemORM.kind == "workspace_analysis",
                    WorkItemORM.status == "active",
                    WorkItemORM.document_ids == selected,
                )
            )
            if existing is not None:
                return _scope(existing)

            row = WorkItemORM(
                work_item_id=f"research_{uuid4().hex}",
                workspace_id=workspace_id,
                title=title,
                kind="workspace_analysis",
                status="active",
                current_stage="preparing_sources",
                document_ids=selected,
            )
            db.add(row)
            return _scope(row)

    async def reopen(self, *, work_item_id: str, user_id: str) -> AcceptedScope:
        async with database.AsyncSessionLocal() as db:
            row = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
            )
            if row is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            return _scope(row)
