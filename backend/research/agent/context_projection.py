"""Build Research model messages from checkpointed Operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from agent_core.context.builder import (
    OperationContextRecord,
    full_operation_context,
    project_lineage,
)
from agent_core.domain.models import Operation


def _page_without_passages(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _page_without_passages(item)
            for key, item in value.items()
            if key not in {"content", "excerpt", "table_markdown"}
        }
    if isinstance(value, (list, tuple)):
        return [_page_without_passages(item) for item in value]
    return value


def research_operation_context(
    operations: tuple[Operation, ...],
    compact: bool,
) -> tuple[OperationContextRecord, ...]:
    records = full_operation_context(operations)
    if not compact:
        return records

    projected = list(records)
    for index, operation in enumerate(operations[:-1]):
        if operation.status != "succeeded":
            continue
        record = records[index]
        data = record.result.get("data") or {}
        if "next_offset" in data or "next_row_offset" in data:
            # A page can be reopened with its original filters, locator and cursor.
            projected[index] = replace(
                record, result={**record.result, "data": _page_without_passages(data)}
            )
        else:
            projected[index] = replace(
                record,
                arguments=project_lineage(record.arguments),
                result={**record.result, "data": project_lineage(data)},
            )
    return tuple(projected)


__all__ = ["research_operation_context"]
