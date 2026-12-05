"""Lease-aware runtime for training-data processing Jobs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from infra.persistence.database import AsyncSessionLocal
from sqlalchemy.ext.asyncio import AsyncSession
from infra.persistence.postgres.models.training_data import TrainingDataJobORM
from agent_training_data.repositories.training_data_job_repository import training_data_job_repository

logger = logging.getLogger(__name__)
ProcessJob = Callable[[AsyncSession, TrainingDataJobORM], Awaitable[None]]


async def _heartbeat_loop(
    job: TrainingDataJobORM,
    *,
    worker_id: str,
    job_types: tuple[str, ...] = ("task_completed", "feedback_changed", "annotation"),
    lease_version: int,
    lease_duration: timedelta,
    heartbeat_interval: float,
) -> None:
    while True:
        await asyncio.sleep(heartbeat_interval)
        now = datetime.now(UTC)
        async with AsyncSessionLocal.begin() as db:
            alive = await training_data_job_repository.heartbeat(
                db,
                job_id=job.job_id,
                worker_id=worker_id,
                lease_version=lease_version,
                now=now,
                lease_duration=lease_duration,
            )
        if not alive:
            raise RuntimeError(f"training-data lease lost: {job.job_id}")


async def run_forever(
    process_job: ProcessJob,
    *,
    job_types: tuple[str, ...] = ("task_completed", "feedback_changed", "annotation"),
    worker_id: str,
    lease_duration: timedelta = timedelta(minutes=5),
    heartbeat_interval: float = 30,
    interval_seconds: float = 2,
    max_attempts: int = 3,
    once: bool = False,
) -> None:
    while True:
        now = datetime.now(UTC)
        async with AsyncSessionLocal.begin() as db:
            job = await training_data_job_repository.claim_one(
                db,
                worker_id=worker_id,
                job_types=job_types,
                now=now,
                lease_duration=lease_duration,
            )
        if job is None:
            if once:
                return
            await asyncio.sleep(interval_seconds)
            continue

        heartbeat_task = asyncio.create_task(
            _heartbeat_loop(
                job,
                worker_id=worker_id,
                lease_version=job.lease_version,
                lease_duration=lease_duration,
                heartbeat_interval=heartbeat_interval,
            )
        )
        try:
            async with AsyncSessionLocal.begin() as db:
                await process_job(db, job)
                completed = await training_data_job_repository.complete(
                    db,
                    job_id=job.job_id,
                    worker_id=worker_id,
                    lease_version=job.lease_version,
                    now=datetime.now(UTC),
                )
                if not completed:
                    logger.warning("training-data completion lost lease job=%s", job.job_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            now = datetime.now(UTC)
            async with AsyncSessionLocal.begin() as db:
                updated = await training_data_job_repository.fail(
                    db,
                    job_id=job.job_id,
                    worker_id=worker_id,
                    lease_version=job.lease_version,
                    attempts=job.attempts,
                    error=str(exc),
                    now=now,
                    max_attempts=max_attempts,
                    retry_delay=timedelta(seconds=min(300, 2 ** job.attempts)),
                )
            if not updated:
                logger.warning("training-data failure lost lease job=%s", job.job_id)
        finally:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)

        if once:
            return


__all__ = ["ProcessJob", "run_forever"]
