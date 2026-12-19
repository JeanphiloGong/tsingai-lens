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


MAX_EXECUTION_PLAN_VERSION = 2**53 - 1
_PLAN_STATUSES = frozenset(
    {
        "in_progress",
        "completed",
        "awaiting_approval",
        "waiting_for_clarification",
        "scientific_refusal",
        "permission_denied",
        "stalled",
        "technical_failure",
        "resource_limited",
    }
)
_PLAN_STEP_STATUSES = frozenset({"pending", "in_progress", "completed", "blocked"})
_MAX_PLAN_STEPS = 32
_MAX_PLAN_ID_LENGTH = 128
_MAX_PLAN_STEP_ID_LENGTH = 128
_MAX_PLAN_ACTION_LENGTH = 240
_MAX_PLAN_TEXT_LENGTH = 512


def parse_execution_plan_version(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= MAX_EXECUTION_PLAN_VERSION else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isdecimal():
        return None
    try:
        version = int(text)
    except (ValueError, OverflowError):
        return None
    return version if 1 <= version <= MAX_EXECUTION_PLAN_VERSION else None


def _bounded_text(value: object, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= maximum else None


def normalize_execution_plan(
    value: object, *, fallback_version: object = None
) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    plan_id = _bounded_text(value.get("plan_id"), _MAX_PLAN_ID_LENGTH)
    plan_version = parse_execution_plan_version(value.get("plan_version", fallback_version))
    status = _bounded_text(value.get("status"), _MAX_PLAN_TEXT_LENGTH)
    raw_steps = value.get("steps")
    if (
        plan_id is None
        or plan_version is None
        or status not in _PLAN_STATUSES
        or not isinstance(raw_steps, list)
        or len(raw_steps) > _MAX_PLAN_STEPS
    ):
        return None
    steps: list[dict[str, str]] = []
    step_ids: set[str] = set()
    for raw_step in raw_steps:
        if not isinstance(raw_step, Mapping):
            return None
        step_id = _bounded_text(raw_step.get("step_id"), _MAX_PLAN_STEP_ID_LENGTH)
        action = _bounded_text(raw_step.get("action"), _MAX_PLAN_ACTION_LENGTH)
        step_status = _bounded_text(raw_step.get("status"), _MAX_PLAN_TEXT_LENGTH)
        if (
            step_id is None
            or step_id in step_ids
            or action is None
            or step_status not in _PLAN_STEP_STATUSES
        ):
            return None
        step_ids.add(step_id)
        steps.append({"step_id": step_id, "action": action, "status": step_status})
    if sum(step["status"] == "in_progress" for step in steps) > 1:
        return None
    plan: dict[str, Any] = {
        "plan_id": plan_id,
        "plan_version": plan_version,
        "status": status,
        "steps": steps,
    }
    for key in ("request", "model_status", "explanation", "blocking_reason"):
        optional = _bounded_text(value.get(key), _MAX_PLAN_TEXT_LENGTH)
        if optional is not None:
            plan[key] = optional
    return plan


def _plan_version(operation: Operation) -> int | None:
    return parse_execution_plan_version(_result_data(operation).get("plan_version"))


def execution_plan_candidates(
    operations: Iterable[Operation],
) -> tuple[tuple[int, str, dict[str, Any]], ...]:
    candidates: list[tuple[int, str, dict[str, Any]]] = []
    for operation in operations:
        if operation.name != "update_execution_plan" or operation.status != "succeeded":
            continue
        data = _result_data(operation)
        version = _plan_version(operation)
        plan = data.get("plan")
        if version is None or not isinstance(plan, Mapping):
            continue
        if parse_execution_plan_version(plan.get("plan_version", version)) != version:
            continue
        operation_id = operation.operation_id
        if not isinstance(operation_id, str) or not operation_id:
            continue
        candidates.append((version, operation_id, dict(plan)))
    return tuple(sorted(candidates, key=lambda item: (item[0], item[1]), reverse=True))


def derive_execution_plan(operations: Iterable[Operation]) -> dict[str, Any] | None:
    candidates = execution_plan_candidates(operations)
    return dict(candidates[0][2]) if candidates else None


def select_execution_plan(
    operations: Iterable[Operation], context_plan: object = None
) -> dict[str, Any] | None:
    candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for version, operation_id, plan in execution_plan_candidates(operations):
        normalized = normalize_execution_plan(plan, fallback_version=version)
        if normalized is not None:
            candidates.append((version, 1, operation_id, normalized))
    normalized_context = normalize_execution_plan(context_plan)
    if normalized_context is not None:
        candidates.append((normalized_context["plan_version"], 0, "", normalized_context))
    if not candidates:
        return None
    return dict(max(candidates, key=lambda item: (item[0], item[1], item[2]))[3])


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
