"""Derive resumable research context from committed Operations."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from agent_core.domain.models import Operation


def _result_data(operation: Operation) -> Mapping[str, Any]:
    result = operation.result
    if not isinstance(result, Mapping):
        return {}
    value = result.get("data")
    return value if isinstance(value, Mapping) else {}


def derive_execution_plan(operations: Iterable[Operation]) -> dict[str, Any] | None:
    updates = [
        operation for operation in operations
        if operation.name == "update_execution_plan"
        and operation.status == "succeeded"
        and _result_data(operation)
    ]
    if not updates:
        return None
    latest = max(
        updates,
        key=lambda item: (
            int(_result_data(item).get("plan_version", 0)),
            item.operation_id,
        ),
    )
    value = _result_data(latest).get("plan")
    return dict(value) if isinstance(value, Mapping) else None


def derive_prior_reading_summary(operations: Iterable[Operation]) -> str:
    records: list[dict[str, object]] = []
    for operation in operations:
        if operation.name != "read_source" or operation.status != "succeeded":
            continue
        data = _result_data(operation)
        if not data.get("complete_source"):
            continue
        records.append({
            "operation_id": operation.operation_id,
            "document_id": data.get("document_id"),
            "source_ref": data.get("source_ref"),
            "source_digest": data.get("source_digest"),
            "page": data.get("page"),
            "message_id": data.get("message_id"),
        })
    return json.dumps(records, ensure_ascii=False, separators=(",", ":"))
