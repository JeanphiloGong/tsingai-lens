"""Normalize completed traces without changing their provenance."""

from __future__ import annotations

from agent_training_data.common.trace import CompletedTaskTrace, NormalizedTrace


def normalize_trace(trace: CompletedTaskTrace) -> NormalizedTrace:
    return NormalizedTrace(
        task_id=trace.task_id,
        output_id=trace.output_id,
        messages=tuple(_message(item) for item in trace.messages),
        tools=tuple(_tool(item) for item in trace.operations),
        citations=tuple(dict(item) for item in trace.citations),
        completed_at=trace.completed_at,
        task_family=trace.task_family,
        origin=trace.origin,
    )


def _message(item: dict) -> dict:
    return {
        "message_id": str(item.get("message_id") or ""),
        "role": str(item.get("role") or ""),
        "content": str(item.get("content") or ""),
        "source_contexts": item.get("source_contexts") or [],
        "citations": item.get("citations") or [],
        "created_at": item.get("created_at"),
    }


def _tool(item: dict) -> dict:
    return {
        "operation_id": str(item.get("operation_id") or ""),
        "name": str(item.get("name") or ""),
        "arguments": item.get("arguments") or {},
        "status": str(item.get("status") or ""),
        "result": item.get("result"),
        "error_code": item.get("error_code"),
    }
