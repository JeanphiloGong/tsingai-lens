"""Current Candidate projection persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.trace import RedactedCandidate
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.conversation import ConversationORM
from infra.persistence.postgres.models.training_data import TrainingDataJobORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import WorkspaceORM


@dataclass(frozen=True)
class CandidateQueryPage:
    items: tuple[TrainingDataCandidateORM, ...]
    processing_count: int
    next_cursor: tuple[datetime, str] | None


class TrainingDataCandidateRepository:
    async def list_for_workspace(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        user_id: str,
        completed_from: datetime | None,
        completed_to: datetime | None,
        task_families: tuple[str, ...],
        status: str | None,
        cursor: tuple[datetime, str] | None,
        limit: int,
    ) -> CandidateQueryPage | None:
        workspace = await db.scalar(
            select(WorkspaceORM.workspace_id).where(
                WorkspaceORM.workspace_id == workspace_id,
                WorkspaceORM.owner_user_id == user_id,
            )
        )
        if workspace is None:
            return None
        scope = (
            select(TrainingDataCandidateORM)
            .join(AgentTaskORM, AgentTaskORM.task_id == TrainingDataCandidateORM.task_id)
            .outerjoin(
                ConversationORM,
                ConversationORM.conversation_id == AgentTaskORM.session_id,
            )
            .outerjoin(
                WorkItemORM,
                WorkItemORM.work_item_id == AgentTaskORM.work_item_id,
            )
            .join(
                WorkspaceORM,
                WorkspaceORM.workspace_id
                == func.coalesce(ConversationORM.workspace_id, WorkItemORM.workspace_id),
            )
            .where(
                WorkspaceORM.workspace_id == workspace_id,
                WorkspaceORM.owner_user_id == user_id,
            )
        )
        if completed_from is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at >= completed_from)
        if completed_to is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at < completed_to)
        if task_families:
            scope = scope.where(TrainingDataCandidateORM.task_family.in_(task_families))
        if status is not None:
            scope = scope.where(TrainingDataCandidateORM.status == status)
        if cursor is not None:
            scope = scope.where(
                or_(
                    TrainingDataCandidateORM.completed_at > cursor[0],
                    and_(
                        TrainingDataCandidateORM.completed_at == cursor[0],
                        TrainingDataCandidateORM.candidate_id > cursor[1],
                    ),
                )
            )
        rows = (
            await db.scalars(
                scope.order_by(
                    TrainingDataCandidateORM.completed_at,
                    TrainingDataCandidateORM.candidate_id,
                ).limit(limit + 1)
            )
        ).all()
        processing = await db.scalar(
            select(func.count(TrainingDataJobORM.job_id))
            .join(AgentTaskORM, AgentTaskORM.task_id == TrainingDataJobORM.task_id)
            .outerjoin(
                ConversationORM,
                ConversationORM.conversation_id == AgentTaskORM.session_id,
            )
            .outerjoin(WorkItemORM, WorkItemORM.work_item_id == AgentTaskORM.work_item_id)
            .join(
                WorkspaceORM,
                WorkspaceORM.workspace_id
                == func.coalesce(ConversationORM.workspace_id, WorkItemORM.workspace_id),
            )
            .where(
                WorkspaceORM.workspace_id == workspace_id,
                WorkspaceORM.owner_user_id == user_id,
                TrainingDataJobORM.status.in_(("queued", "running")),
            )
        )
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = (last.completed_at, last.candidate_id)
        return CandidateQueryPage(tuple(rows), int(processing or 0), next_cursor)

    async def read_current(
        self, db: AsyncSession, *, task_id: str, output_id: str
    ) -> TrainingDataCandidateORM | None:
        return await db.scalar(
            select(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.task_id == task_id,
                TrainingDataCandidateORM.output_id == output_id,
            )
        )

    async def replace_current(
        self,
        db: AsyncSession,
        *,
        candidate: RedactedCandidate,
        processing_revision: int,
        feedback_revision: int | None,
        feedback: list[dict],
        now: datetime,
    ) -> None:
        current = await db.scalar(
            select(TrainingDataCandidateORM)
            .where(
                TrainingDataCandidateORM.task_id == candidate.task_id,
                TrainingDataCandidateORM.output_id == candidate.output_id,
            )
            .with_for_update()
        )
        if current is not None and (
            processing_revision < current.processing_revision
            or (
                feedback_revision is not None
                and current.feedback_revision is not None
                and feedback_revision <= current.feedback_revision
            )
        ):
            return
        status = "ready" if not candidate.exclusions else "excluded"
        if current is None:
            db.add(
                TrainingDataCandidateORM(
                    candidate_id=f"candidate_{candidate.task_id}_{candidate.output_id}",
                    task_id=candidate.task_id,
                    output_id=candidate.output_id,
                    processing_revision=processing_revision,
                    feedback_revision=feedback_revision,
                    status=status,
                    normalized_payload=candidate.payload,
                    feedback=feedback,
                    redactions=list(candidate.redactions),
                    exclusions=list(candidate.exclusions),
                    completed_at=candidate.completed_at,
                    task_family=candidate.task_family,
                    created_at=now,
                    updated_at=now,
                )
            )
            return
        current.processing_revision = processing_revision
        if feedback_revision is not None:
            current.feedback_revision = feedback_revision
        current.status = status
        current.normalized_payload = candidate.payload
        current.feedback = feedback
        current.redactions = list(candidate.redactions)
        current.exclusions = list(candidate.exclusions)
        current.completed_at = candidate.completed_at
        current.task_family = candidate.task_family
        current.updated_at = now


training_data_candidate_repository = TrainingDataCandidateRepository()

__all__ = ["TrainingDataCandidateRepository", "training_data_candidate_repository"]
