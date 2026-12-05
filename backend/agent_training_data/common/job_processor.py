"""Process one claimed training-data Job into the current Candidate projection."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.redaction import redact_and_validate
from agent_training_data.common.trace_normalization import normalize_trace
from infra.persistence.postgres.models.training_data import TrainingDataJobORM
from agent_training_data.repositories.training_data_candidate_repository import training_data_candidate_repository
from agent_training_data.repositories.training_data_job_repository import training_data_job_repository
from agent_training_data.repositories.training_data_trace_repository import training_data_trace_repository


class CompletedOutputUnavailable(RuntimeError):
    """The claimed Job no longer has a readable completed output."""


async def process_job(db: AsyncSession, job: TrainingDataJobORM) -> None:
    trace = await training_data_trace_repository.load_completed_output(
        db, task_id=job.task_id, output_id=job.output_id
    )
    if trace is None:
        raise CompletedOutputUnavailable(job.output_id)
    candidate = redact_and_validate(normalize_trace(trace))
    feedback = list(
        await training_data_trace_repository.load_current_feedback(
            db, output_id=job.output_id
        )
    )
    await training_data_candidate_repository.replace_current(
        db,
        candidate=candidate,
        processing_revision=job.trigger_revision,
        feedback_revision=(
            job.trigger_revision if job.job_type == "feedback_changed" else None
        ),
        feedback=feedback,
        now=datetime.now(UTC),
    )
    if not candidate.exclusions:
        await training_data_job_repository.enqueue_annotation(
            db,
            task_id=job.task_id,
            output_id=job.output_id,
            revision=job.trigger_revision,
            now=datetime.now(UTC),
        )


__all__ = ["CompletedOutputUnavailable", "process_job"]
