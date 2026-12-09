"""Persist SFT annotations and deterministic training decisions."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.sft.annotation import TaskAnnotation, TrainingDecision
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM


class CandidateNotFound(LookupError):
    pass


class StaleCandidate(ValueError):
    pass


class TrainingDataAnnotationRepository:
    async def save(
        self,
        db: AsyncSession,
        *,
        candidate_id: str,
        processing_revision: int,
        annotation: TaskAnnotation,
        decision: TrainingDecision,
    ) -> None:
        candidate = await db.scalar(
            select(TrainingDataCandidateORM)
            .where(TrainingDataCandidateORM.candidate_id == candidate_id)
            .with_for_update()
        )
        if candidate is None:
            raise CandidateNotFound(candidate_id)
        if candidate.processing_revision != processing_revision:
            raise StaleCandidate(candidate_id)
        candidate.annotation = {
            "satisfaction": annotation.satisfaction,
            "task_family": annotation.task_family,
            "task_tags": list(annotation.task_tags),
            "confidence": annotation.confidence,
            "evidence_refs": list(annotation.evidence_refs),
            "reason": annotation.reason,
        }
        candidate.decision = {
            "status": decision.status,
            "eligible": decision.eligible,
            "reason": decision.reason,
            "rule_version": decision.rule_version,
        }


training_data_annotation_repository = TrainingDataAnnotationRepository()
