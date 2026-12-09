"""Preview candidate selections and publish immutable SFT archives."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from agent_training_data.common.redaction import redact_value
from agent_training_data.common.trace import split_for_task
from agent_training_data.repositories.sft_export_repository import sft_export_repository
from agent_training_data.repositories.training_data_candidate_repository import (
    training_data_candidate_repository,
)
from agent_training_data.sft.dataset import (
    SPLITS,
    AuditRow,
    audit_line,
    build_zip,
    training_line,
    training_messages,
)
from exceptions import RequestInvalidException
from infra.persistence import database
from infra.persistence.file import object_store
from infra.persistence.postgres.models.training_data import (
    SftExportRunORM,
    TrainingDataCandidateORM,
)

CURRENT_DATASET_CONTRACT = "sft-v1"
STREAM_LIMIT_BYTES = 50 * 1024 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExportRunView:
    export_id: str
    mode: str
    status: str
    row_count: int
    digest: str | None
    download_expires_at: datetime | None
    error: str | None
    dataset_contract: str

    @classmethod
    def from_run(cls, run: SftExportRunORM) -> ExportRunView:
        return cls(
            run.export_id,
            run.mode,
            run.status,
            run.row_count,
            run.digest,
            run.download_expires_at,
            run.error,
            run.dataset_contract,
        )


@dataclass(frozen=True)
class ExportPreview:
    exportable_count: int
    split_counts: dict[str, int]
    estimated_bytes: int
    dataset_contract: str


def _select_rows(
    candidates: tuple[TrainingDataCandidateORM, ...],
) -> tuple[list[tuple[AuditRow, list[dict[str, str]]]], dict[str, list[str]]]:
    rows = []
    excluded = {}
    for candidate in candidates:
        decision = candidate.decision or {}
        reasons = sorted({item["code"] for item in candidate.exclusions if item.get("code")})
        if candidate.status != "ready" or decision.get("status") != "eligible" or reasons:
            excluded[candidate.candidate_id] = reasons or [
                decision.get("reason") or decision.get("status")
                or ("annotation_pending" if candidate.status == "ready" else candidate.status)
            ]
            continue

        payload = candidate.normalized_payload
        data = redact_value(
            {
                "messages": payload.get("messages") or [],
                "tools": payload.get("tools") or [],
                "citations": payload.get("citations") or [],
                "feedback": candidate.feedback or [],
                "annotation": candidate.annotation,
                "decision": decision,
            },
            [],
            "export",
        )
        row = AuditRow(
            candidate_id=candidate.candidate_id,
            task_id=candidate.task_id,
            output_id=candidate.output_id,
            split=split_for_task(candidate.task_id),
            dataset_contract=CURRENT_DATASET_CONTRACT,
            **data,
        )
        messages = training_messages(row)
        if not messages or messages[-1]["role"] != "assistant":
            excluded[candidate.candidate_id] = ["empty_output"]
        elif not any(message["role"] == "user" for message in messages):
            excluded[candidate.candidate_id] = ["missing_user_message"]
        else:
            rows.append((row, messages))
    return rows, excluded


async def preview_export(
    *,
    completed_from: datetime | None,
    completed_to: datetime | None,
    task_families: tuple[str, ...],
    status: str | None,
    candidate_ids: tuple[str, ...],
) -> ExportPreview:
    async with database.AsyncSessionLocal() as db:
        candidates = await training_data_candidate_repository.list_for_export(
            db,
            completed_from=completed_from,
            completed_to=completed_to,
            task_families=task_families,
            status=status,
            candidate_ids=candidate_ids,
        )
    rows, _ = _select_rows(candidates)
    counts = dict.fromkeys(SPLITS, 0)
    estimated = 0
    for row, messages in rows:
        counts[row.split] += 1
        estimated += len(audit_line(row)) + len(training_line(messages))
    return ExportPreview(len(rows), counts, estimated, CURRENT_DATASET_CONTRACT)


async def create_export(
    *,
    filters: dict[str, Any],
    completed_from: datetime | None,
    completed_to: datetime | None,
    task_families: tuple[str, ...],
    status: str | None,
    candidate_ids: tuple[str, ...],
) -> ExportRunView:
    async with database.AsyncSessionLocal.begin() as db:
        now = datetime.now(UTC)
        candidates = await training_data_candidate_repository.list_for_export(
            db,
            completed_from=completed_from,
            completed_to=completed_to,
            task_families=task_families,
            status=status,
            candidate_ids=candidate_ids,
        )
        rows, excluded = _select_rows(candidates)
        payload = await run_in_threadpool(
            build_zip,
            rows,
            filters=filters,
            dataset_contract=CURRENT_DATASET_CONTRACT,
            excluded_candidates=excluded,
        )
        mode = "stream" if len(payload) <= STREAM_LIMIT_BYTES else "object"
        export_id = f"sft_export_{uuid4().hex}"
        export = await sft_export_repository.create(
            db,
            export_id=export_id,
            filters=filters,
            candidate_ids=[row.candidate_id for row, _ in rows],
            dataset_contract=CURRENT_DATASET_CONTRACT,
            mode=mode,
            now=now,
        )
        digest = sha256(payload).hexdigest()
        artifact_key = f"exports/{export_id}/{CURRENT_DATASET_CONTRACT}.zip"
        try:
            await run_in_threadpool(object_store.Store.write, artifact_key, payload, digest)
        except OSError:
            logger.exception("Could not store SFT export %s", export_id)
            try:
                await run_in_threadpool(object_store.Store.delete, artifact_key)
            except OSError:
                logger.exception("Could not remove partial SFT export %s", export_id)
            sft_export_repository.fail(
                export, error="export_failed", completed_at=datetime.now(UTC)
            )
        else:
            await sft_export_repository.complete(
                db,
                export=export,
                row_count=len(rows),
                digest=digest,
                artifact_key=artifact_key,
                completed_at=datetime.now(UTC),
            )
        return ExportRunView.from_run(export)


async def read_export(export_id: str) -> ExportRunView | None:
    async with database.AsyncSessionLocal() as db:
        export = await sft_export_repository.read(db, export_id=export_id)
        return None if export is None else ExportRunView.from_run(export)


async def download_export(export_id: str) -> bytes:
    async with database.AsyncSessionLocal() as db:
        export = await sft_export_repository.read(db, export_id=export_id)
        if export is None:
            raise RequestInvalidException("Export not found.", data={"code": "export_not_found"})
        if export.status == "failed":
            raise RequestInvalidException("Export failed.", data={"code": "export_failed"})
        if export.status != "completed":
            raise RequestInvalidException("Export is still processing.", data={"code": "export_not_ready"})
        artifact_key, digest = export.artifact_key, export.digest

    if artifact_key and digest:
        try:
            return await run_in_threadpool(object_store.Store.read, artifact_key, digest)
        except (OSError, ValueError):
            logger.exception("Could not read SFT export %s", export_id)

    raise RequestInvalidException(
        "The export file is unavailable. Create a new export.",
        data={"code": "export_artifact_unavailable"},
    )
