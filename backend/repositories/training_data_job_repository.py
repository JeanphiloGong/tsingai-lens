"""Persistence operations for training-data processing jobs."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from infra.persistence.postgres.models.training_data import TrainingDataJobORM


class TrainingDataJobRepository:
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
            trigger_kind="task_completed",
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
            trigger_kind="feedback_changed",
            trigger_revision=feedback_revision,
            status="queued",
            attempts=0,
            available_at=now,
            created_at=now,
            updated_at=now,
        ).on_conflict_do_nothing(constraint="uq_training_data_job_trigger")
        await db.execute(statement)


training_data_job_repository = TrainingDataJobRepository()

__all__ = ["TrainingDataJobRepository", "training_data_job_repository"]
