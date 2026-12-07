"""Persistence operations for training-data processing jobs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from infra.persistence.postgres.models.training_data import (
    TrainingDataCandidateORM,
    TrainingDataJobORM,
)


@dataclass(frozen=True)
class TrainingDataSummary:
    waiting_count: int
    processed_count: int
    failed_count: int
    exportable_count: int


class TrainingDataJobRepository:
    async def read_summary(self, db: AsyncSession) -> TrainingDataSummary:
        waiting = await db.scalar(
            select(func.count()).select_from(TrainingDataJobORM).where(
                TrainingDataJobORM.status.in_(("queued", "running"))
            )
        )
        failed_jobs = await db.scalar(
            select(func.count()).select_from(TrainingDataJobORM).where(
                TrainingDataJobORM.status == "dead_letter"
            )
        )
        processed = await db.scalar(
            select(func.count()).select_from(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.status.in_(("ready", "excluded"))
            )
        )
        failed_candidates = await db.scalar(
            select(func.count()).select_from(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.status == "failed"
            )
        )
        exportable = await db.scalar(
            select(func.count()).select_from(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.status == "ready",
                TrainingDataCandidateORM.decision["status"].as_string() == "eligible",
            )
        )
        return TrainingDataSummary(
            waiting_count=int(waiting or 0),
            processed_count=int(processed or 0),
            failed_count=int(failed_jobs or 0) + int(failed_candidates or 0),
            exportable_count=int(exportable or 0),
        )

    async def enqueue_task_completion(
        self,
        db: AsyncSession,
        *,
        task_id: str,
        output_id: str,
        revision: int,
        now: datetime,
    ) -> None:
        statement = insert(TrainingDataJobORM).values(
            job_id=f"training_job_{task_id}_{output_id}_{revision}",
            task_id=task_id,
            output_id=output_id,
            job_type="task_completed",
            trigger_revision=revision,
            status="queued",
            attempts=0,
            available_at=now,
            created_at=now,
            updated_at=now,
        ).on_conflict_do_nothing(constraint="uq_training_data_job_trigger")
        await db.execute(statement)

    async def enqueue_feedback_change(
        self,
        db: AsyncSession,
        *,
        task_id: str,
        output_id: str,
        feedback_revision: int,
        now: datetime,
    ) -> None:
        statement = insert(TrainingDataJobORM).values(
            job_id=f"training_feedback_{task_id}_{output_id}_{feedback_revision}",
            task_id=task_id,
            output_id=output_id,
            job_type="feedback_changed",
            trigger_revision=feedback_revision,
            status="queued",
            attempts=0,
            available_at=now,
            created_at=now,
            updated_at=now,
        ).on_conflict_do_nothing(constraint="uq_training_data_job_trigger")
        await db.execute(statement)

    async def enqueue_annotation(
        self,
        db: AsyncSession,
        *,
        task_id: str,
        output_id: str,
        revision: int,
        now: datetime,
    ) -> None:
        statement = insert(TrainingDataJobORM).values(
            job_id=f"training_annotation_{task_id}_{output_id}_{revision}",
            task_id=task_id,
            output_id=output_id,
            job_type="annotation",
            trigger_revision=revision,
            status="queued",
            attempts=0,
            available_at=now,
            created_at=now,
            updated_at=now,
        ).on_conflict_do_nothing(constraint="uq_training_data_job_trigger")
        await db.execute(statement)

    async def claim_one(
        self,
        db: AsyncSession,
        *,
        worker_id: str,
        job_types: tuple[str, ...],
        now: datetime,
        lease_duration: timedelta,
    ) -> TrainingDataJobORM | None:
        job = await db.scalar(
            select(TrainingDataJobORM)
            .where(
                TrainingDataJobORM.job_type.in_(job_types),
                or_(
                    and_(
                        TrainingDataJobORM.status == "queued",
                        TrainingDataJobORM.available_at <= now,
                    ),
                    and_(
                        TrainingDataJobORM.status == "running",
                        TrainingDataJobORM.lease_expires_at < now,
                    ),
                )
            )
            .order_by(
                TrainingDataJobORM.available_at,
                TrainingDataJobORM.created_at,
            )
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.lease_owner = worker_id
        job.lease_version += 1
        job.lease_expires_at = now + lease_duration
        job.heartbeat_at = now
        job.updated_at = now
        return job

    async def heartbeat(
        self,
        db: AsyncSession,
        *,
        job_id: str,
        worker_id: str,
        lease_version: int,
        now: datetime,
        lease_duration: timedelta,
    ) -> bool:
        result = await db.execute(
            update(TrainingDataJobORM)
            .where(
                TrainingDataJobORM.job_id == job_id,
                TrainingDataJobORM.status == "running",
                TrainingDataJobORM.lease_owner == worker_id,
                TrainingDataJobORM.lease_version == lease_version,
            )
            .values(
                heartbeat_at=now,
                lease_expires_at=now + lease_duration,
                updated_at=now,
            )
        )
        return result.rowcount == 1

    async def complete(
        self,
        db: AsyncSession,
        *,
        job_id: str,
        worker_id: str,
        lease_version: int,
        now: datetime,
    ) -> bool:
        result = await db.execute(
            update(TrainingDataJobORM)
            .where(
                TrainingDataJobORM.job_id == job_id,
                TrainingDataJobORM.status == "running",
                TrainingDataJobORM.lease_owner == worker_id,
                TrainingDataJobORM.lease_version == lease_version,
            )
            .values(
                status="completed",
                lease_owner=None,
                lease_expires_at=None,
                heartbeat_at=None,
                updated_at=now,
            )
        )
        return result.rowcount == 1

    async def fail(
        self,
        db: AsyncSession,
        *,
        job_id: str,
        worker_id: str,
        lease_version: int,
        attempts: int,
        error: str,
        now: datetime,
        max_attempts: int,
        retry_delay: timedelta,
    ) -> bool:
        terminal = attempts >= max_attempts
        result = await db.execute(
            update(TrainingDataJobORM)
            .where(
                TrainingDataJobORM.job_id == job_id,
                TrainingDataJobORM.status == "running",
                TrainingDataJobORM.lease_owner == worker_id,
                TrainingDataJobORM.lease_version == lease_version,
            )
            .values(
                status="dead_letter" if terminal else "queued",
                available_at=now + retry_delay,
                lease_owner=None,
                lease_expires_at=None,
                heartbeat_at=None,
                last_error=error[:512],
                updated_at=now,
            )
        )
        return result.rowcount == 1


training_data_job_repository = TrainingDataJobRepository()

__all__ = [
    "TrainingDataJobRepository",
    "TrainingDataSummary",
    "training_data_job_repository",
]
