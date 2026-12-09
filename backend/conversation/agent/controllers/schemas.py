from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


TaskStatus = Literal[
    "accepted",
    "running",
    "approval_required",
    "completed",
    "failed",
    "interrupted",
    "cancelled",
]


class TaskAcceptedResponse(BaseModel):
    task_id: str
    trigger_message_id: str
    status: Literal["accepted"]


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task_id: str
    conversation_id: str
    trigger_message_id: str | None
    final_message_id: str | None
    status: TaskStatus
    permission_mode: Literal["auto", "confirm", "read_only"]
    permission_revision: int
    checkpoint_revision: int
    error_code: str | None = None
    active_operation_id: str | None
    active_operation: dict[str, object] | None = None
    started_at: datetime
    updated_at: datetime


class TaskTranscriptArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    kind: Literal["source", "table", "figure", "image", "text"]
    title: str
    summary: str | None = None
    href: str | None = None
    image_url: str | None = None
    alt: str | None = None
    page: int | str | None = None
    heading_path: str | None = None
    caption: str | None = None


class TaskTranscriptEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entry_id: str
    task_id: str
    sequence: int
    checkpoint_revision: int
    kind: Literal[
        "narration",
        "tool_use",
        "tool_result",
        "error",
        "final_message_ref",
    ]
    model_turn_id: str | None = None
    operation_id: str | None = None
    tool_call_id: str | None = None
    tool_name: str | None = None
    effective_permission_mode: Literal["auto", "confirm", "read_only"] | None = None
    authorization_revision: int | None = None
    decision_basis: str | None = None
    text: str | None = None
    summary: str | None = None
    safe_input: dict[str, Any] | None = None
    safe_output: str | None = None
    output_truncated: bool | None = None
    artifacts: list[TaskTranscriptArtifact] = Field(default_factory=list)
    message_id: str | None = None


class TaskTranscriptResponse(BaseModel):
    permission_mode: Literal["auto", "confirm", "read_only"]
    permission_revision: int
    task_id: str
    checkpoint_revision: int
    items: list[TaskTranscriptEntry]


class TaskListResponse(BaseModel):
    items: list[TaskResponse]
    limit: int
    offset: int


class StopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    expected_checkpoint_revision: int = Field(ge=0, strict=True)


class OperationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    decision: Literal["approved", "rejected"]
    arguments_digest: str = Field(min_length=64, max_length=64)


class TaskActionResponse(BaseModel):
    task_id: str
    status: Literal["accepted", "interrupted"]


class OperationDecisionResponse(BaseModel):
    operation_id: str
    task_id: str
    status: Literal["approved", "rejected"]


__all__ = [
    "OperationDecisionRequest",
    "OperationDecisionResponse",
    "ResumeRequest",
    "StopRequest",
    "TaskAcceptedResponse",
    "TaskActionResponse",
    "TaskListResponse",
    "TaskResponse",
    "TaskTranscriptArtifact",
    "TaskTranscriptEntry",
    "TaskTranscriptResponse",
    "TaskStatus",
]
