from __future__ import annotations

import json
from typing import Any


def trace_text(value: Any, limit: int = 8000) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] + "...[truncated]" if len(text) > limit else text or None


def trace_json(
    value: Any,
    limit: int = 12000,
) -> dict[str, Any] | list[Any] | str | None:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return trace_text(value, limit)
    return value if len(encoded) <= limit else encoded[:limit] + "...[truncated]"
