"""Apply deterministic redaction and citation eligibility checks."""

from __future__ import annotations

import re
from typing import Any

from agent_training_data.common.trace import NormalizedTrace, RedactedCandidate

_SECRET = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|authorization|bearer)\s*[:=]\s*[^\s,;]+"
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_SECRET_KEYS = {"api_key", "apikey", "access_token", "authorization", "bearer", "password"}


def redact_and_validate(trace: NormalizedTrace) -> RedactedCandidate:
    redactions: list[dict[str, str]] = []
    exclusions: list[dict[str, str]] = []
    messages = tuple(redact_value(item, redactions, "messages") for item in trace.messages)
    tools = tuple(redact_value(item, redactions, "tools") for item in trace.tools)
    citations = tuple(
        item for item in trace.citations if _valid_citation(item, exclusions)
    )
    if not any(item.get("role") == "assistant" and item.get("content") for item in messages):
        exclusions.append({"code": "empty_output", "detail": "no assistant output"})
    return RedactedCandidate(
        task_id=trace.task_id,
        output_id=trace.output_id,
        payload={"messages": messages, "tools": tools, "citations": citations},
        redactions=tuple(redactions),
        exclusions=tuple(exclusions),
        completed_at=trace.completed_at,
        task_family=trace.task_family,
    )


def redact_value(value: Any, redactions: list[dict[str, str]], path: str) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            item_path = f"{path}.{key}"
            if key.lower().replace("-", "_") in _SECRET_KEYS and item is not None:
                redactions.append({"path": item_path, "kind": "secret"})
                result[key] = "[REDACTED_SECRET]"
            else:
                result[key] = redact_value(item, redactions, item_path)
        return result
    if isinstance(value, list):
        return [redact_value(item, redactions, f"{path}[{index}]") for index, item in enumerate(value)]
    if not isinstance(value, str):
        return value
    updated = _SECRET.sub("[REDACTED_SECRET]", value)
    if updated != value:
        redactions.append({"path": path, "kind": "secret"})
    email_updated = _EMAIL.sub("[REDACTED_EMAIL]", updated)
    if email_updated != updated:
        redactions.append({"path": path, "kind": "email"})
    return email_updated


def _valid_citation(item: dict, exclusions: list[dict[str, str]]) -> bool:
    if not item.get("document_id") or not item.get("source_ref"):
        exclusions.append({"code": "invalid_citation", "detail": "missing document_id or source_ref"})
        return False
    return True
