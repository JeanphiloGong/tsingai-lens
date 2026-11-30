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

from agent_training_data.common.job_worker import run_forever
from infra.persistence.database import AsyncSessionLocal, DatabaseSettings, build_database_engine

logger = logging.getLogger(__name__)


async def process_job(_job) -> None:
    raise RuntimeError(
        "training-data processor is not configured; implement Common V4 before enabling this worker"
    )


async def run(*, once: bool, interval_seconds: float, lease_seconds: float, heartbeat_seconds: float) -> None:
    engine = build_database_engine(DatabaseSettings())
    AsyncSessionLocal.configure(bind=engine)
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    try:
        await run_forever(
            process_job,
            worker_id=f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex}",
            lease_duration=timedelta(seconds=lease_seconds),
            heartbeat_interval=heartbeat_seconds,
            interval_seconds=interval_seconds,
            once=once,
        )
    finally:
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
