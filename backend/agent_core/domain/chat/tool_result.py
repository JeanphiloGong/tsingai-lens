"""Structured results returned by Agent tool handlers."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Mapping

from agent_core.domain.chat.resource_ref import ChatResourceRef


class ToolResultStatus(StrEnum):
    SUCCEEDED = "succeeded"
    QUEUED = "queued"
    FAILED = "failed"


@dataclass(frozen=True)
class ChatToolResult:
    tool_call_id: str
    status: ToolResultStatus
    data: Mapping[str, Any] = field(default_factory=dict)
    resource_refs: tuple[ChatResourceRef, ...] = ()
    warnings: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str | None = None

    def __post_init__(self) -> None:
        if self.status is ToolResultStatus.FAILED:
            if not self.error_code:
                raise ValueError("failed tool result requires error_code")
            if not self.error_message:
                raise ValueError("failed tool result requires error_message")
        elif self.error_code is not None or self.error_message is not None:
            raise ValueError("successful tool result cannot contain an error")
        if self.status is ToolResultStatus.QUEUED and not self.resource_refs:
            raise ValueError("queued tool result requires a resource reference")

    def for_call(self, tool_call_id: str) -> "ChatToolResult":
        return replace(self, tool_call_id=tool_call_id)


__all__ = ["ChatToolResult", "ToolResultStatus"]
