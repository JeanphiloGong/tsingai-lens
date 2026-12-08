"""Stable offline trace values used by Common normalization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class CompletedTaskTrace:
    task_id: str
    output_id: str
    messages: tuple[dict[str, Any], ...]
    operations: tuple[dict[str, Any], ...]
    tool_results: tuple[dict[str, Any], ...]
    citations: tuple[dict[str, Any], ...]
    completed_at: datetime
    task_family: str | None
    origin: str
    transcript: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class NormalizedTrace:
    task_id: str
    output_id: str
    messages: tuple[dict[str, Any], ...]
    tools: tuple[dict[str, Any], ...]
    citations: tuple[dict[str, Any], ...]
    completed_at: datetime
    task_family: str | None
    origin: str


@dataclass(frozen=True)
class RedactedCandidate:
    task_id: str
    output_id: str
    payload: dict[str, Any]
    redactions: tuple[dict[str, str], ...]
    exclusions: tuple[dict[str, str], ...]
    completed_at: datetime
    task_family: str | None
