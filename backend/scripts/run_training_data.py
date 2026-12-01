#!/usr/bin/env python3
"""Run the lease-aware training-data Job process."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import socket
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from agent_training_data.common.job_processor import process_job
from agent_training_data.common.job_worker import run_forever
from agent_training_data.sft.annotation_processor import process_annotation_job
from infra.llm.chat_model import OpenAIChatModel
from agent_core.application.model import ModelTurn
from infra.persistence.database import AsyncSessionLocal, DatabaseSettings, build_database_engine

logger = logging.getLogger(__name__)


async def run(*, once: bool, interval_seconds: float, lease_seconds: float, heartbeat_seconds: float) -> None:
    engine = build_database_engine(DatabaseSettings())
    AsyncSessionLocal.configure(bind=engine)
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    model = OpenAIChatModel()

    async def model_call(system_prompt: str, user_prompt: str) -> ModelTurn:
        return ModelTurn(
            content=await model.respond_json(
                system_prompt=system_prompt,
                user_input=user_prompt,
                max_output_tokens=1200,
            )
        )

    async def candidate_loop(worker_id: str) -> None:
        await run_forever(
            process_job,
            job_types=("task_completed", "feedback_changed"),
            worker_id=f"{worker_id}:candidate",
            lease_duration=timedelta(seconds=lease_seconds),
            heartbeat_interval=heartbeat_seconds,
            interval_seconds=interval_seconds,
            once=once,
        )

    async def annotation_loop(worker_id: str) -> None:
        async def process(db, job):
            await process_annotation_job(db, job=job, model_call=model_call)

        await run_forever(
            process,
            job_types=("annotation",),
            worker_id=f"{worker_id}:annotation",
            lease_duration=timedelta(seconds=lease_seconds),
            heartbeat_interval=heartbeat_seconds,
            interval_seconds=interval_seconds,
            once=once,
        )

    try:
        await asyncio.gather(
            candidate_loop(f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex}"),
            annotation_loop(f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex}"),
        )
    finally:
        await model.aclose()
        await engine.dispose()
        loop.remove_signal_handler(signal.SIGTERM)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the training-data Job worker")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--lease-seconds", type=float, default=300)
    parser.add_argument("--heartbeat-seconds", type=float, default=30)
    args = parser.parse_args()
    if not 0 < args.heartbeat_seconds < args.lease_seconds or args.interval <= 0:
        parser.error("heartbeat must be positive and shorter than lease; interval must be positive")
    try:
        asyncio.run(
            run(
                once=args.once,
                interval_seconds=args.interval,
                lease_seconds=args.lease_seconds,
                heartbeat_seconds=args.heartbeat_seconds,
            )
        )
    except (KeyboardInterrupt, asyncio.CancelledError):
        return


if __name__ == "__main__":
    main()
