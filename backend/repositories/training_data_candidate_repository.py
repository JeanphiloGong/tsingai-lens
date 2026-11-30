"""Current Candidate projection persistence."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.trace import RedactedCandidate
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM


class TrainingDataCandidateRepository:
    async def replace_current(
        self,
        db: AsyncSession,
        *,
        candidate: RedactedCandidate,
        processing_revision: int,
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
        if current is not None and current.processing_revision >= processing_revision:
            return
        status = "ready" if not candidate.exclusions else "excluded"
        if current is None:
            db.add(
                TrainingDataCandidateORM(
                    candidate_id=f"candidate_{candidate.task_id}_{candidate.output_id}",
                    task_id=candidate.task_id,
                    output_id=candidate.output_id,
                    processing_revision=processing_revision,
                    status=status,
                    normalized_payload=candidate.payload,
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
        current.status = status
        current.normalized_payload = candidate.payload
        current.redactions = list(candidate.redactions)
        current.exclusions = list(candidate.exclusions)
        current.completed_at = candidate.completed_at
        current.task_family = candidate.task_family
        current.updated_at = now


training_data_candidate_repository = TrainingDataCandidateRepository()

__all__ = ["TrainingDataCandidateRepository", "training_data_candidate_repository"]
