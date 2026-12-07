from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from infra.persistence.file import object_store
from agent_training_data.repositories.sft_export_repository import sft_export_repository
from agent_training_data.repositories.training_data_candidate_repository import (
    training_data_candidate_repository,
)

STREAM_LIMIT_BYTES = 50 * 1024 * 1024


def _row(candidate, *, dataset_version: str) -> dict:
    payload = candidate.normalized_payload
    return {
        "candidate_id": candidate.candidate_id,
        "task_id": candidate.task_id,
        "output_id": candidate.output_id,
        "messages": payload.get("messages", []),
        "tools": payload.get("tools", []),
        "citations": payload.get("citations", []),
        "feedback": candidate.feedback or [],
        "annotation": candidate.annotation,
        "decision": candidate.decision or {},
        "split": _split(candidate.task_id),
        "dataset_version": dataset_version,
    }


def _split(task_id: str) -> str:
    bucket = int.from_bytes(sha256(task_id.encode("utf-8")).digest()[:4], "big") % 100
    return "test" if bucket < 10 else "validation" if bucket < 20 else "train"


def _bundle(rows: list[dict]) -> bytes:
    dataset = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows
    ).encode("utf-8")
    manifest = {
        "dataset_version": rows[0]["dataset_version"] if rows else "sft-v1",
        "row_count": len(rows),
        "files": ["dataset.jsonl", "manifest.json", "quality-report.json"],
    }
    quality = {"row_count": len(rows), "excluded_count": 0, "issues": []}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("dataset.jsonl", dataset)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("quality-report.json", json.dumps(quality, ensure_ascii=False))
    return buffer.getvalue()


async def create_export(
    db,
    *,
    filters: dict,
    completed_from: datetime | None,
    completed_to: datetime | None,
    task_families: tuple[str, ...],
    dataset_version: str,
    now: datetime,
) -> str:
    candidates = await training_data_candidate_repository.list_exportable(
        db,
        completed_from=completed_from,
        completed_to=completed_to,
        task_families=task_families,
    )
    rows = [_row(candidate, dataset_version=dataset_version) for candidate in candidates]
    payload = _bundle(rows)
    mode = "stream" if len(payload) <= STREAM_LIMIT_BYTES else "object"
    export_id = f"sft_export_{uuid4().hex}"
    export = await sft_export_repository.create(
        db,
        export_id=export_id,
        filters=filters,
        candidate_ids=[candidate.candidate_id for candidate in candidates],
        dataset_contract=dataset_version,
        mode=mode,
        now=now,
    )
    artifact_key = None
    if mode == "object":
        artifact_key = f"exports/{export_id}/{dataset_version}.zip"
        digest = sha256(payload).hexdigest()
        object_store.Store.write(artifact_key, payload, digest)
    else:
        digest = sha256(payload).hexdigest()
    await sft_export_repository.complete(
        db,
        export=export,
        row_count=len(rows),
        digest=digest,
        artifact_key=artifact_key,
        completed_at=now,
    )
    return export_id


async def build_bundle_for_export(
    db,
    *,
    candidate_ids: tuple[str, ...],
    dataset_version: str = "sft-v1",
) -> bytes:
    candidates = await training_data_candidate_repository.read_by_ids(
        db, candidate_ids=candidate_ids
    )
    rows = [_row(candidate, dataset_version=dataset_version) for candidate in candidates]
    return _bundle(rows)
