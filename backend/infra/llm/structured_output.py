from __future__ import annotations

import json
from typing import Any


class StructuredOutputError(ValueError):
    """The provider returned content that violates the JSON output contract."""


def message_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item if isinstance(item, str) else getattr(item, "text", "")
            for item in content
        ]
        return "\n".join(
            item.strip()
            for item in parts
            if isinstance(item, str) and item.strip()
        )
    return str(content or "").strip()


def parse_json_object(content: Any) -> Any:
    text = message_content(content)
    if not text:
        raise StructuredOutputError("structured output returned empty content")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError("structured output was not valid JSON") from exc
