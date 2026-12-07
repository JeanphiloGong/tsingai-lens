"""Build Research-specific Operation context without changing durable state."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_core.context.builder import OperationContextRecord, project_lineage
from agent_core.domain.models import Operation


_PRESERVE_FULL_STATUSES = frozenset(
    {
        "requested",
        "approval_required",
        "approved",
        "running",
        "failed",
        "needs_reconciliation",
    }
)
_RECENT_OPERATION_COUNT = 6


def _project_result(operation: Operation) -> dict[str, Any]:
    result = operation.result if isinstance(operation.result, Mapping) else {}
    raw_data = result.get("data")
    projected: dict[str, Any] = {
        "status": result.get("status", operation.status),
        "data": project_lineage(raw_data or {}),
        "context_projection": (
            "The complete Operation result remains in the durable checkpoint. "
            "This bounded data is only for continuation context."
        ),
    }
    resource_refs = result.get("resource_refs")
    if resource_refs is not None:
        projected["resource_refs"] = project_lineage(resource_refs)
    error_code = result.get("error_code") or operation.error_code
    if error_code:
        projected["error_code"] = error_code
    error_message = result.get("error_message") or operation.error_message
    if error_message:
        projected["error_message"] = str(error_message)[:500]
    return projected


def research_operation_context(
    operations: tuple[Operation, ...],
    compact: bool,
) -> tuple[OperationContextRecord, ...]:
    """Project old successful Operations for one Research model request."""
    history_cutoff = max(0, len(operations) - _RECENT_OPERATION_COUNT)
    records: list[OperationContextRecord] = []
    for index, operation in enumerate(operations):
        project = (
            compact
            and index < history_cutoff
            and operation.status not in _PRESERVE_FULL_STATUSES
        )
        records.append(
            OperationContextRecord(
                operation_id=operation.operation_id,
                tool_call_id=operation.tool_call_id or operation.operation_id,
                name=operation.name,
                arguments_digest=operation.arguments_digest,
                arguments=(
                    project_lineage(operation.arguments)
                    if project
                    else operation.arguments
                ),
                result=(
                    _project_result(operation)
                    if project
                    else operation.result or {
                        "status": operation.status,
                        "error_code": operation.error_code,
                    }
                ),
            )
        )
    return tuple(records)


__all__ = ["research_operation_context"]
