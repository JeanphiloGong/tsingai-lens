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
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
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
    timeline_id: str | None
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


@dataclass(frozen=True)
class WorkItemTimeline:
    conversation_id: str
    work_item_id: str
    workspace_id: str
    stage: str
    revision: int


@dataclass(frozen=True)
class TimelineMessage:
    message_id: str
    parent_message_id: str | None
    role: str
    content: str
    created_at: datetime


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
    timeline_id = await db.scalar(
        select(ConversationORM.conversation_id).where(
            ConversationORM.work_item_id == row.work_item_id
        )
    )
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
        timeline_id=timeline_id,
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
    async def get_or_create_timeline(
        self, *, work_item_id: str, user_id: str
    ) -> WorkItemTimeline:
        async with database.AsyncSessionLocal() as db, db.begin():
            return await self.ensure_timeline(
                db,
                work_item_id=work_item_id,
                user_id=user_id,
            )

    async def ensure_timeline(
        self,
        db,
        *,
        work_item_id: str,
        user_id: str,
    ) -> WorkItemTimeline:
        row = (
            await db.execute(
                select(WorkItemORM, WorkspaceORM.owner_user_id)
                .join(WorkspaceORM, WorkspaceORM.workspace_id == WorkItemORM.workspace_id)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise ResourceNotFoundException(
                data={"code": "research_work_item_not_found"}
            )
        item, owner_user_id = row
        conversation = await db.scalar(
            select(ConversationORM)
            .where(ConversationORM.work_item_id == work_item_id)
            .with_for_update()
        )
        if conversation is None:
            now = datetime.now(UTC)
            conversation = ConversationORM(
                conversation_id=f"conv_{uuid4().hex}",
                work_item_id=work_item_id,
                workspace_id=item.workspace_id,
                user_id=owner_user_id,
                title=item.title,
                created_at=now,
                updated_at=now,
            )
            db.add(conversation)
            await db.flush()
        return WorkItemTimeline(
            conversation_id=conversation.conversation_id,
            work_item_id=work_item_id,
            workspace_id=item.workspace_id,
            stage=item.current_stage,
            revision=item.revision,
        )

    async def read_timeline(
        self, *, work_item_id: str, user_id: str
    ) -> WorkItemTimeline:
        async with database.AsyncSessionLocal() as db:
            row = await db.execute(
                select(
                    ConversationORM.conversation_id,
                    ConversationORM.workspace_id,
                    WorkItemORM.current_stage,
                    WorkItemORM.revision,
                )
                .join(
                    WorkItemORM,
                    WorkItemORM.work_item_id == ConversationORM.work_item_id,
                )
                .join(
                    WorkspaceORM,
                    WorkspaceORM.workspace_id == WorkItemORM.workspace_id,
                )
                .where(
                    ConversationORM.work_item_id == work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
            ).one_or_none()
            if row is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_timeline_not_found"}
                )
            conversation_id, workspace_id, stage, revision = row
            return WorkItemTimeline(
                conversation_id=conversation_id,
                work_item_id=work_item_id,
                workspace_id=workspace_id,
                stage=stage,
                revision=revision,
            )

    async def read_timeline_messages(
        self, *, work_item_id: str, user_id: str
    ) -> tuple[TimelineMessage, ...]:
        timeline = await self.read_timeline(work_item_id=work_item_id, user_id=user_id)
        async with database.AsyncSessionLocal() as db:
            rows = (
                await db.scalars(
                    select(MessageORM)
                    .where(MessageORM.conversation_id == timeline.conversation_id)
                    .order_by(MessageORM.created_at, MessageORM.message_id)
                )
            ).all()
            tasks = (
                await db.scalars(
                    select(AgentTaskORM)
                    .where(AgentTaskORM.work_item_id == work_item_id)
                    .order_by(AgentTaskORM.started_at, AgentTaskORM.task_id)
                )
            ).all()
        messages = {
            row.message_id: TimelineMessage(
                message_id=row.message_id,
                parent_message_id=row.parent_message_id,
                role=row.role,
                content=row.content,
                created_at=row.created_at,
            )
            for row in rows
        }
        for task in tasks:
            for item in task.checkpoint.get("messages", []):
                message_id = str(item.get("message_id") or "")
                if not message_id or message_id in messages:
                    continue
                created_at = item.get("created_at")
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at)
                if not isinstance(created_at, datetime):
                    created_at = task.updated_at
                messages[message_id] = TimelineMessage(
                    message_id=message_id,
                    parent_message_id=item.get("parent_message_id"),
                    role=str(item.get("role") or "assistant"),
                    content=str(item.get("content") or ""),
                    created_at=created_at,
                )
        return tuple(
            sorted(messages.values(), key=lambda item: (item.created_at, item.message_id))
        )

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
