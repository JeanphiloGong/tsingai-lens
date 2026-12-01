"""Current Candidate projection persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.trace import RedactedCandidate
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM


@dataclass(frozen=True)
class CandidateQueryPage:
    items: tuple[TrainingDataCandidateORM, ...]
    total_count: int


class TrainingDataCandidateRepository:
    async def list_all(
        self,
        db: AsyncSession,
        *,
        completed_from: datetime | None,
        completed_to: datetime | None,
        task_families: tuple[str, ...],
        status: str | None,
        offset: int,
        limit: int,
    ) -> CandidateQueryPage:
        scope = select(TrainingDataCandidateORM)
        if completed_from is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at >= completed_from)
        if completed_to is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at < completed_to)
        if task_families:
            scope = scope.where(TrainingDataCandidateORM.task_family.in_(task_families))
        if status is not None:
            scope = scope.where(TrainingDataCandidateORM.status == status)
        rows = (
            await db.scalars(
                scope.order_by(
                    TrainingDataCandidateORM.completed_at,
                    TrainingDataCandidateORM.candidate_id,
                )
                .offset(offset)
                .limit(limit)
            )
        ).all()
        total_count = await db.scalar(
            select(func.count()).select_from(scope.order_by(None).subquery())
        )
        return CandidateQueryPage(tuple(rows), int(total_count or 0))

    async def list_exportable(
        self,
        db: AsyncSession,
        *,
        completed_from: datetime | None,
        completed_to: datetime | None,
        task_families: tuple[str, ...],
    ) -> tuple[TrainingDataCandidateORM, ...]:
        statement = select(TrainingDataCandidateORM).where(
            TrainingDataCandidateORM.status == "ready",
            TrainingDataCandidateORM.decision["status"].as_string() == "eligible",
        )
        if completed_from is not None:
            statement = statement.where(TrainingDataCandidateORM.completed_at >= completed_from)
        if completed_to is not None:
            statement = statement.where(TrainingDataCandidateORM.completed_at < completed_to)
        if task_families:
            statement = statement.where(TrainingDataCandidateORM.task_family.in_(task_families))
        rows = await db.scalars(
            statement.order_by(
                TrainingDataCandidateORM.completed_at,
                TrainingDataCandidateORM.candidate_id,
            )
        )
        return tuple(rows.all())

    async def read_current(
        self, db: AsyncSession, *, task_id: str, output_id: str
    ) -> TrainingDataCandidateORM | None:
        return await db.scalar(
            select(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.task_id == task_id,
                TrainingDataCandidateORM.output_id == output_id,
            )
        )

    async def read_by_ids(
        self, db: AsyncSession, *, candidate_ids: tuple[str, ...]
    ) -> tuple[TrainingDataCandidateORM, ...]:
        if not candidate_ids:
            return ()
        rows = await db.scalars(
            select(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.candidate_id.in_(candidate_ids)
            )
        )
        by_id = {row.candidate_id: row for row in rows.all()}
        return tuple(by_id[candidate_id] for candidate_id in candidate_ids if candidate_id in by_id)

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
