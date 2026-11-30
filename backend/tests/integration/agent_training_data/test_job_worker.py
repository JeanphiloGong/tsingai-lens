from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agent_training_data.common.job_worker import run_forever
from infra.persistence.postgres.models.training_data import TrainingDataJobORM


pytestmark = pytest.mark.anyio


async def _insert_job(postgres_session_factory, *, job_id: str) -> None:
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            TrainingDataJobORM(
                job_id=job_id,
                task_id=f"task-{job_id}",
                output_id=f"output-{job_id}",
                trigger_kind="task_completed",
                trigger_revision=1,
                status="queued",
                attempts=0,
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )


async def test_worker_claims_and_completes_job(postgres_session_factory):
    await _insert_job(postgres_session_factory, job_id="worker-complete")
    processed: list[str] = []

    async def process(_db, job: TrainingDataJobORM) -> None:
        processed.append(job.job_id)

    await run_forever(
        process,
        worker_id="worker-a",
        lease_duration=timedelta(seconds=30),
        heartbeat_interval=0.01,
        once=True,
    )

    async with postgres_session_factory() as db:
        job = await db.scalar(
            select(TrainingDataJobORM).where(
                TrainingDataJobORM.job_id == "worker-complete"
            )
        )
    assert processed == ["worker-complete"]
    assert job is not None
    assert job.status == "completed"
    assert job.attempts == 1
    assert job.lease_owner is None


async def test_worker_moves_repeated_failures_to_dead_letter(postgres_session_factory):
    await _insert_job(postgres_session_factory, job_id="worker-failure")

    async def process(_db, _job: TrainingDataJobORM) -> None:
        raise RuntimeError("normalization failed")

    for _ in range(3):
        async with postgres_session_factory() as db:
            job = await db.scalar(
                select(TrainingDataJobORM).where(
                    TrainingDataJobORM.job_id == "worker-failure"
                )
            )
            assert job is not None
            job.available_at = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()
        await run_forever(
            process,
            worker_id=f"worker-{_}",
            lease_duration=timedelta(seconds=30),
            heartbeat_interval=0.01,
            max_attempts=3,
            once=True,
        )

    async with postgres_session_factory() as db:
        job = await db.scalar(
            select(TrainingDataJobORM).where(
                TrainingDataJobORM.job_id == "worker-failure"
            )
        )
    assert job is not None
    assert job.status == "dead_letter"
    assert job.attempts == 3
    assert job.last_error == "normalization failed"
