"""Durable execution context stored inside an Agent Task checkpoint."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ContextState:
    working_summary: str = ""
    compacted_message_ids: tuple[str, ...] = ()
    execution_plan: dict[str, Any] | None = None
    prior_reading_summary: str = ""

    @classmethod
    def from_checkpoint(cls, value: object) -> "ContextState":
        if not isinstance(value, Mapping):
            return cls()
        plan = value.get("execution_plan")
        raw_ids = value.get("compacted_message_ids", ())
        message_ids = raw_ids if isinstance(raw_ids, (list, tuple)) else ()
        return cls(
            working_summary=str(value.get("working_summary") or ""),
            compacted_message_ids=tuple(
                str(item) for item in message_ids if str(item).strip()
            ),
            execution_plan=dict(plan) if isinstance(plan, Mapping) else None,
            prior_reading_summary=str(value.get("prior_reading_summary") or ""),
        )

    def to_checkpoint(self) -> dict[str, Any]:
        return {
            "working_summary": self.working_summary,
            "compacted_message_ids": list(self.compacted_message_ids),
            "execution_plan": self.execution_plan,
            "prior_reading_summary": self.prior_reading_summary,
        }

    def with_summary(
        self, *, summary: str, message_ids: tuple[str, ...]
    ) -> "ContextState":
        return ContextState(
            working_summary=summary,
            compacted_message_ids=message_ids,
            execution_plan=self.execution_plan,
            prior_reading_summary=self.prior_reading_summary,
        )

    def with_plan(self, plan: dict[str, Any] | None) -> "ContextState":
        return ContextState(
            working_summary=self.working_summary,
            compacted_message_ids=self.compacted_message_ids,
            execution_plan=plan,
            prior_reading_summary=self.prior_reading_summary,
        )

    def with_reading_summary(self, summary: str) -> "ContextState":
        return ContextState(
            working_summary=self.working_summary,
            compacted_message_ids=self.compacted_message_ids,
            execution_plan=self.execution_plan,
            prior_reading_summary=summary,
        )
