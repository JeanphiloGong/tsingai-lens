"""Serialize the audit and Chat SFT files for one fixed export."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

SPLITS = ("train", "validation", "test")


@dataclass(frozen=True)
class AuditRow:
    candidate_id: str
    task_id: str
    output_id: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    feedback: list[dict[str, Any]]
    annotation: dict[str, Any] | None
    decision: dict[str, Any]
    split: str
    dataset_contract: str


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def audit_line(row: AuditRow) -> bytes:
    return _json_bytes(asdict(row)) + b"\n"


def training_messages(row: AuditRow) -> list[dict[str, str]]:
    messages = []
    for item in row.messages:
        role = item.get("role")
        content = item.get("content")
        if role in ("system", "user", "assistant") and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content})
        if item.get("message_id") == row.output_id:
            return messages if role == "assistant" and isinstance(content, str) and content.strip() else []
    return []


def training_line(messages: list[dict[str, str]]) -> bytes:
    return _json_bytes({"messages": messages}) + b"\n"


def build_zip(
    rows: Sequence[tuple[AuditRow, list[dict[str, str]]]],
    *,
    filters: dict[str, Any],
    dataset_contract: str,
    excluded_candidates: dict[str, list[str]],
) -> bytes:
    training = {split: bytearray() for split in SPLITS}
    counts = dict.fromkeys(SPLITS, 0)
    audit = bytearray()
    for row, messages in rows:
        audit.extend(audit_line(row))
        training[row.split].extend(training_line(messages))
        counts[row.split] += 1

    issue_counts = Counter(code for reasons in excluded_candidates.values() for code in reasons)
    quality = {
        "row_count": len(rows),
        "excluded_count": len(excluded_candidates),
        "issues": [
            {"code": code, "count": count}
            for code, count in sorted(issue_counts.items())
        ],
        "excluded_candidates": [
            {"candidate_id": candidate_id, "reasons": reasons}
            for candidate_id, reasons in excluded_candidates.items()
        ],
    }
    files = {
        "audit/dataset.jsonl": audit,
        **{f"training/{split}.jsonl": payload for split, payload in training.items()},
        "quality-report.json": _json_bytes(quality),
    }
    manifest = {
        "schema_version": "sft-export-2",
        "dataset_contract": dataset_contract,
        "candidate_count": len(rows),
        "audit_row_count": len(rows),
        "training_row_counts": counts,
        "filters": filters,
        "files": [
            {"path": path, "bytes": len(payload), "sha256": sha256(payload).hexdigest()}
            for path, payload in files.items()
        ],
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, payload in files.items():
            archive.writestr(ZipInfo(path), payload, compress_type=ZIP_DEFLATED)
        archive.writestr(ZipInfo("manifest.json"), _json_bytes(manifest), compress_type=ZIP_DEFLATED)
    return buffer.getvalue()
