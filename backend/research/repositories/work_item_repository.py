"""Repository for Research Work Item intake, reads, and stage commits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence import database
from infra.persistence.postgres.models.work_item import (
    ResearchWorkItemRevisionORM,
    ResearchWorkItemTaskORM,
    WorkItemORM,
)
from infra.persistence.postgres.models.workspace import DocumentORM, WorkspaceORM


@dataclass(frozen=True)
class AcceptedScope:
    work_item_id: str
    workspace_id: str
    title: str
    kind: str
    current_stage: str
    document_ids: tuple[str, ...]


@dataclass(frozen=True)
class WorkItemDetail:
    work_item_id: str
    workspace_id: str
    title: str
    kind: str
    status: str
    current_stage: str
    objective_id: str | None
    parent_work_item_id: str | None
    document_ids: tuple[str, ...]
    input_revision_ids: tuple[str, ...]
    output_revision_ids: tuple[str, ...]
    task_ids: tuple[str, ...]
    requires_user_confirmation: bool
    blocked_reason: str | None
    revision: int


def _scope(row: WorkItemORM) -> AcceptedScope:
    return AcceptedScope(
        work_item_id=row.work_item_id,
        workspace_id=row.workspace_id,
        title=row.title,
        kind=row.kind,
        current_stage=row.current_stage,
        document_ids=tuple(row.document_ids),
    )


async def _detail(db, row: WorkItemORM) -> WorkItemDetail:
    task_ids = tuple(
        await db.scalars(
            select(ResearchWorkItemTaskORM.task_id)
            .where(ResearchWorkItemTaskORM.work_item_id == row.work_item_id)
            .order_by(ResearchWorkItemTaskORM.created_at, ResearchWorkItemTaskORM.task_id)
        )
    )
    return WorkItemDetail(
        work_item_id=row.work_item_id,
        workspace_id=row.workspace_id,
        title=row.title,
        kind=row.kind,
        status=row.status,
        current_stage=row.current_stage,
        objective_id=row.objective_id,
        parent_work_item_id=row.parent_work_item_id,
        document_ids=tuple(row.document_ids),
        input_revision_ids=tuple(row.input_revision_ids or ()),
        output_revision_ids=tuple(row.output_revision_ids or ()),
        task_ids=task_ids,
        requires_user_confirmation=row.requires_user_confirmation,
        blocked_reason=row.blocked_reason,
        revision=row.revision,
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

    async def read_detail(self, *, work_item_id: str, user_id: str) -> WorkItemDetail:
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
            return await _detail(db, row)

    async def commit_stage(
        self,
        *,
        work_item_id: str,
        user_id: str,
        task_id: str,
        expected_revision: int,
        output_revisions: tuple[tuple[str, str], ...],
        next_stage: str,
        input_revision_ids: tuple[str, ...] = (),
        status: str = "active",
        blocked_reason: str | None = None,
    ) -> WorkItemDetail:
        if not next_stage.strip():
            raise RequestInvalidException(data={"code": "research_stage_invalid"})
        async with database.AsyncSessionLocal() as db, db.begin():
            row = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if row is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            if row.revision != expected_revision:
                raise ResourceConflictException(
                    "research Work Item revision is stale",
                    data={
                        "code": "research_revision_conflict",
                        "revision": row.revision,
                    },
                )
            task = await db.scalar(
                select(AgentTaskORM)
                .join(
                    ResearchWorkItemTaskORM,
                    ResearchWorkItemTaskORM.task_id == AgentTaskORM.task_id,
                )
                .where(
                    ResearchWorkItemTaskORM.work_item_id == work_item_id,
                    ResearchWorkItemTaskORM.work_item_revision == expected_revision,
                    ResearchWorkItemTaskORM.task_id == task_id,
                    AgentTaskORM.status == "completed",
                )
            )
            if task is None:
                raise RequestInvalidException(
                    data={"code": "research_stage_result_invalid"}
                )
            if status not in {"active", "waiting_for_review", "blocked", "completed", "failed", "cancelled"}:
                raise RequestInvalidException(data={"code": "research_stage_invalid"})
            completed_stage = row.current_stage
            output_ids = tuple(dict.fromkeys(item[1] for item in output_revisions))
            row.input_revision_ids = list(dict.fromkeys(input_revision_ids))
            row.output_revision_ids = list(
                dict.fromkeys((*row.output_revision_ids, *output_ids))
            )
            row.current_stage = next_stage
            row.status = status
            row.blocked_reason = blocked_reason
            row.revision += 1
            row.updated_at = datetime.now(UTC)
            for revision_kind, revision_id in output_revisions:
                db.add(
                    ResearchWorkItemRevisionORM(
                        work_item_id=work_item_id,
                        stage=completed_stage,
                        revision_kind=revision_kind,
                        revision_id=revision_id,
                        role="output",
                    )
                )
            return await _detail(db, row)
