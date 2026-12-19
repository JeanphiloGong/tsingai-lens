"""Repository for Research Work Item intake, reads, and stage commits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import String, case, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB

from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
from research.discovery.domain.objective import ObjectiveFactSet
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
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
from research.repositories.objective_repository import ObjectiveRepo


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
class ObjectiveWorkItem:
    work_item_id: str
    status: str
    current_stage: str
    revision: int
    document_count: int
    requires_user_confirmation: bool
    blocked_reason: str | None
    task_id: str | None
    task_status: str | None
    error_code: str | None
    analysis_version: int | None = None


OBJECTIVE_STAGE_ACTIONS = {
    "defining_scope": "reconstruct_experiments",
    "reconstructing_experiments": "reconstruct_experiments",
    "selecting_experiments": "select_objective_experiments",
    "synthesizing_findings": "synthesize_findings",
}


def _stage_error_code():
    checkpoint = AgentTaskORM.checkpoint
    return case(
        (
            cast(checkpoint["operations"], JSONB).contains(
                [{"status": "needs_reconciliation"}]
            ),
            "needs_reconciliation",
        ),
        else_=checkpoint["error_code"].as_string(),
    )


def _stage_task_id():
    # Timeline messages and earlier stages are not attempts at this action.
    link = ResearchWorkItemTaskORM
    return (
        select(link.task_id)
        .where(
            link.work_item_id == WorkItemORM.work_item_id,
            link.work_item_revision == WorkItemORM.revision,
            link.stage == WorkItemORM.current_stage,
            link.action
            == case(OBJECTIVE_STAGE_ACTIONS, value=WorkItemORM.current_stage),
        )
        .order_by(link.created_at.desc(), link.task_id.desc())
        .limit(1)
        .correlate(WorkItemORM)
        .scalar_subquery()
    )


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
            .order_by(
                ResearchWorkItemTaskORM.created_at, ResearchWorkItemTaskORM.task_id
            )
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
    @staticmethod
    async def objective_progress(
        *, workspace_id: str, user_id: str, objective_ids: tuple[str, ...]
    ) -> dict[str, ObjectiveWorkItem]:
        if not objective_ids:
            return {}
        item = WorkItemORM
        task = AgentTaskORM
        link = ResearchWorkItemRevisionORM
        analysis = ObjectiveAnalysisORM
        completed_version = (
            select(case((func.count() == 1, func.max(analysis.analysis_version)), else_=None))
            .select_from(link)
            .join(analysis, cast(analysis.analysis_version, String) == link.revision_id)
            .where(
                link.work_item_id == item.work_item_id,
                link.stage == "synthesizing_findings",
                link.revision_kind == "objective_analysis",
                link.role == "output",
                analysis.workspace_id == item.workspace_id,
                analysis.objective_id == item.objective_id,
                analysis.payload["work_item_id"].as_string() == item.work_item_id,
                analysis.status == "succeeded",
                item.status == "completed",
                item.current_stage == "completed",
            )
            .correlate(item)
            .scalar_subquery()
        )
        statement = (
            select(
                completed_version.label("analysis_version"),
                item.objective_id,
                item.work_item_id,
                item.status,
                item.current_stage,
                item.revision,
                func.jsonb_array_length(item.document_ids).label("document_count"),
                item.requires_user_confirmation,
                item.blocked_reason,
                task.task_id,
                task.status.label("task_status"),
                _stage_error_code().label("error_code"),
            )
            .join_from(item, WorkspaceORM)
            .outerjoin(
                task,
                (task.task_id == _stage_task_id()) & (task.work_item_id == item.work_item_id),
            )
            .where(
                WorkspaceORM.owner_user_id == user_id,
                item.workspace_id == workspace_id,
                item.kind == "objective_research",
                item.objective_id.in_(objective_ids),
            )
            .order_by(item.created_at.desc(), item.work_item_id.desc())
        )
        async with database.AsyncSessionLocal() as db:
            rows = (await db.execute(statement)).mappings().all()
        progress: dict[str, ObjectiveWorkItem] = {}
        ambiguous: set[str] = set()
        for row in rows:
            identifier = row["objective_id"]
            previous = progress.get(identifier)
            # Never guess between two live scopes for the same question.
            if previous and previous.status == "active" and row["status"] == "active":
                ambiguous.add(identifier)
            if previous is None or row["status"] == "active":
                progress[identifier] = ObjectiveWorkItem(
                    **{k: v for k, v in row.items() if k != "objective_id"}
                )
        return {key: value for key, value in progress.items() if key not in ambiguous}

    @staticmethod
    async def current_stage_task(db, work_item_id: str) -> tuple[str, str] | None:
        row = (
            await db.execute(
                select(
                    AgentTaskORM.task_id,
                    AgentTaskORM.status,
                    _stage_error_code().label("error_code"),
                )
                .join(WorkItemORM, WorkItemORM.work_item_id == AgentTaskORM.work_item_id)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    AgentTaskORM.task_id == _stage_task_id(),
                )
            )
        ).one_or_none()
        if row and row.error_code == "needs_reconciliation":
            raise ResourceConflictException(
                "An operation needs reconciliation", data={"code": "needs_reconciliation"}
            )
        return (row.task_id, row.status) if row else None

    @staticmethod
    async def record_rejected_output(
        *, work_item_id: str, user_id: str, task_id: str, reason: str
    ) -> None:
        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkspaceORM.owner_user_id == user_id,
                    WorkItemORM.work_item_id == work_item_id,
                    WorkItemORM.status == "active",
                )
                .with_for_update()
            )
            if item and await WorkItemRepository.current_stage_task(
                db, work_item_id
            ) == (task_id, "completed"):
                item.blocked_reason = reason
                item.updated_at = datetime.now(UTC)

    async def mark_failed(
        self,
        *,
        work_item_id: str,
        user_id: str,
        expected_revision: int,
        reason: str,
    ) -> WorkItemDetail:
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
                    data={
                        "code": "research_revision_conflict",
                        "revision": row.revision,
                    }
                )
            row.status = "failed"
            row.current_stage = "failed"
            row.blocked_reason = reason
            row.revision += 1
            row.updated_at = datetime.now(UTC)
            await db.flush()
            return await _detail(db, row)

    async def begin_discovery(
        self, *, work_item_id: str, user_id: str
    ) -> WorkItemDetail:
        async with database.AsyncSessionLocal() as db, db.begin():
            row = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkItemORM.kind == "workspace_analysis",
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if row is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            if row.current_stage == "objectives_created":
                return await _detail(db, row)
            if row.current_stage != "discovering_objectives" or row.status != "active":
                raise RequestInvalidException(data={"code": "research_stage_invalid"})
            row.current_stage = "discovering_objectives"
            row.revision += 1
            row.updated_at = datetime.now(UTC)
            await db.flush()
            return await _detail(db, row)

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
                .join(
                    WorkspaceORM, WorkspaceORM.workspace_id == WorkItemORM.workspace_id
                )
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
            row = (
                await db.execute(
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
            sorted(
                messages.values(), key=lambda item: (item.created_at, item.message_id)
            )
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
                raise RequestInvalidException(data={"code": "workspace_has_no_papers"})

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
                current_stage="discovering_objectives",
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
            if status not in {
                "active",
                "waiting_for_review",
                "blocked",
                "completed",
                "failed",
                "cancelled",
            }:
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

    async def materialize_discovery(
        self,
        *,
        work_item_id: str,
        user_id: str,
        task_id: str,
        expected_revision: int,
        facts: ObjectiveFactSet,
    ) -> WorkItemDetail:
        async with database.AsyncSessionLocal() as db, db.begin():
            parent = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkItemORM.kind == "workspace_analysis",
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if parent is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            if parent.revision != expected_revision:
                raise ResourceConflictException(
                    "research Work Item revision is stale",
                    data={
                        "code": "research_revision_conflict",
                        "revision": parent.revision,
                    },
                )
            if parent.current_stage != "discovering_objectives":
                raise RequestInvalidException(data={"code": "research_stage_invalid"})
            task = await db.scalar(
                select(AgentTaskORM)
                .join(
                    ResearchWorkItemTaskORM,
                    ResearchWorkItemTaskORM.task_id == AgentTaskORM.task_id,
                )
                .where(
                    ResearchWorkItemTaskORM.work_item_id == work_item_id,
                    ResearchWorkItemTaskORM.task_id == task_id,
                    ResearchWorkItemTaskORM.work_item_revision == expected_revision,
                    AgentTaskORM.status == "completed",
                )
                .with_for_update()
            )
            if task is None:
                raise RequestInvalidException(
                    data={"code": "research_stage_result_invalid"}
                )

            expected_document_ids = tuple(parent.document_ids or ())
            fact_document_ids = tuple(
                item.document_id for item in facts.document_inputs
            )
            if fact_document_ids != expected_document_ids:
                raise ResourceConflictException(
                    "discovery inputs do not match the Work Item scope",
                    data={"code": "prepared_document_input_stale"},
                )

            await ObjectiveRepo.replace(parent.workspace_id, facts, db=db)
            if not facts.research_objectives:
                parent.status = "blocked"
                parent.blocked_reason = "research_inputs_insufficient"
                parent.revision += 1
                parent.updated_at = datetime.now(UTC)
                await db.flush()
                return await _detail(db, parent)

            for objective in facts.research_objectives:
                child = await db.scalar(
                    select(WorkItemORM)
                    .where(
                        WorkItemORM.parent_work_item_id == parent.work_item_id,
                        WorkItemORM.objective_id == objective.objective_id,
                    )
                    .with_for_update()
                )
                if child is None:
                    db.add(
                        WorkItemORM(
                            work_item_id=f"research_{uuid4().hex}",
                            workspace_id=parent.workspace_id,
                            title=objective.question,
                            kind="objective_research",
                            status="active",
                            current_stage="defining_scope",
                            objective_id=objective.objective_id,
                            parent_work_item_id=parent.work_item_id,
                            document_ids=list(expected_document_ids),
                            input_revision_ids=[],
                            output_revision_ids=[],
                            requires_user_confirmation=False,
                            revision=0,
                        )
                    )
                revision = await db.scalar(
                    select(ResearchWorkItemRevisionORM).where(
                        ResearchWorkItemRevisionORM.work_item_id == parent.work_item_id,
                        ResearchWorkItemRevisionORM.stage == parent.current_stage,
                        ResearchWorkItemRevisionORM.revision_kind == "objective",
                        ResearchWorkItemRevisionORM.revision_id
                        == objective.objective_id,
                        ResearchWorkItemRevisionORM.role == "output",
                    )
                )
                if revision is None:
                    db.add(
                        ResearchWorkItemRevisionORM(
                            work_item_id=parent.work_item_id,
                            stage=parent.current_stage,
                            revision_kind="objective",
                            revision_id=objective.objective_id,
                            role="output",
                        )
                    )

            parent.output_revision_ids = list(
                dict.fromkeys(
                    [
                        *(parent.output_revision_ids or []),
                        *(
                            objective.objective_id
                            for objective in facts.research_objectives
                        ),
                    ]
                )
            )
            parent.current_stage = "objectives_created"
            parent.revision += 1
            parent.updated_at = datetime.now(UTC)
            await db.flush()
            return await _detail(db, parent)

    async def lock_stage(self, db, context, user_id: str) -> WorkItemDetail:
        item = await db.scalar(
            select(WorkItemORM)
            .join(WorkspaceORM)
            .where(
                WorkItemORM.work_item_id == context.work_item_id,
                WorkItemORM.workspace_id == context.workspace_id,
                WorkItemORM.kind == "objective_research",
                WorkspaceORM.owner_user_id == user_id,
            )
            .with_for_update()
        )
        if item is None:
            raise ResourceNotFoundException(data={"code": "research_work_item_not_found"})
        if (
            item.status != "active"
            or item.revision != context.work_item_revision
            or item.current_stage != context.stage
            or item.requires_user_confirmation
            or OBJECTIVE_STAGE_ACTIONS.get(context.stage) != context.action
            or await self.current_stage_task(db, item.work_item_id)
            != (context.task_id, "completed")
        ):
            raise ResourceConflictException(
                "Stale task", data={"code": "research_revision_conflict"}
            )
        return await _detail(db, item)

    async def lock_objective_scope(self, db, item: WorkItemDetail) -> dict:
        objective = await db.get(
            ObjectiveResearchORM, (item.workspace_id, item.objective_id), with_for_update=True
        )
        if objective is None:
            raise ResourceNotFoundException(data={"code": "objective_not_found"})
        return dict(objective.payload)

    async def reconstruction_outputs(self, db, work_item_id: str, kind: str) -> list[str]:
        link = ResearchWorkItemRevisionORM
        return list(
            await db.scalars(
                select(link.revision_id)
                .where(
                    link.work_item_id == work_item_id,
                    link.role == "output",
                    link.stage.in_(("defining_scope", "reconstructing_experiments")),
                    link.revision_kind == kind,
                )
                .order_by(link.created_at, link.revision_id)
            )
        )

    async def reconstruction(self, db, work_item_id: str, *, revision: int):
        # Only the last attempt of the preceding stage can have committed it.
        link = ResearchWorkItemTaskORM
        return (
            await db.execute(
                select(link.task_id, AgentTaskORM.checkpoint, AgentTaskORM.status)
                .join(AgentTaskORM, AgentTaskORM.task_id == link.task_id)
                .where(
                    link.work_item_id == work_item_id,
                    link.work_item_revision == revision - 1,
                    link.action == "reconstruct_experiments",
                    link.stage.in_(("defining_scope", "reconstructing_experiments")),
                    AgentTaskORM.work_item_id == work_item_id,
                )
                .order_by(link.created_at.desc(), link.task_id.desc())
                .limit(1)
            )
        ).one_or_none()

    async def accepted_selection_task(self, db, work_item_id, revision):
        link = ResearchWorkItemTaskORM
        return await db.scalar(
            select(link.task_id)
            .join(AgentTaskORM, AgentTaskORM.task_id == link.task_id)
            .where(
                link.work_item_id == work_item_id,
                link.work_item_revision == revision,
                link.stage == "selecting_experiments",
                link.action == "select_objective_experiments",
                AgentTaskORM.work_item_id == work_item_id,
                AgentTaskORM.status == "completed",
            )
            .order_by(link.created_at.desc(), link.task_id.desc())
            .limit(1)
        )

    async def commit_task_revisions(
        self,
        db,
        *,
        work_item_id: str,
        user_id: str,
        task_id: str,
        expected_revision: int,
        revision_ids: tuple[tuple[str, str], ...],
        next_stage: str,
        document_ids: tuple[str, ...] = (),
        status: str = "active",
    ) -> WorkItemDetail:
        if status not in {
            "active",
            "waiting_for_review",
            "blocked",
            "completed",
            "failed",
            "cancelled",
        }:
            raise RequestInvalidException(data={"code": "research_stage_invalid"})
        item = await db.scalar(
            select(WorkItemORM)
            .join(WorkspaceORM)
            .where(
                WorkItemORM.work_item_id == work_item_id,
                WorkspaceORM.owner_user_id == user_id,
            )
            .with_for_update()
        )
        if item is None:
            raise ResourceNotFoundException(
                data={"code": "research_work_item_not_found"}
            )
        if item.revision != expected_revision:
            requested_ids = {revision_id for _kind, revision_id in revision_ids}
            if (
                item.current_stage == next_stage
                and requested_ids
                and requested_ids <= set(item.output_revision_ids or ())
            ):
                return await _detail(db, item)
            raise ResourceConflictException(
                "research Work Item revision is stale",
                data={
                    "code": "research_revision_conflict",
                    "revision": item.revision,
                },
            )
        # Only the latest attempt at this stage can publish its output.
        if await self.current_stage_task(db, work_item_id) != (task_id, "completed"):
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        requested_documents = set(document_ids)
        if requested_documents and not requested_documents <= set(
            item.document_ids or ()
        ):
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        completed_stage = item.current_stage
        for revision_kind, revision_id in revision_ids:
            existing = await db.scalar(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.work_item_id == work_item_id,
                    ResearchWorkItemRevisionORM.stage == completed_stage,
                    ResearchWorkItemRevisionORM.revision_kind == revision_kind,
                    ResearchWorkItemRevisionORM.revision_id == revision_id,
                    ResearchWorkItemRevisionORM.role == "output",
                )
            )
            if existing is None:
                db.add(
                    ResearchWorkItemRevisionORM(
                        work_item_id=work_item_id,
                        stage=completed_stage,
                        revision_kind=revision_kind,
                        revision_id=revision_id,
                        role="output",
                    )
                )
        item.output_revision_ids = list(
            dict.fromkeys(
                [
                    *(item.output_revision_ids or []),
                    *(revision_id for _kind, revision_id in revision_ids),
                ]
            )
        )
        item.current_stage = next_stage
        item.status = status
        item.blocked_reason = None
        item.revision += 1
        item.updated_at = datetime.now(UTC)
        await db.flush()
        return await _detail(db, item)
