"""Research Agent capability for recording source-grounded Evidence drafts."""

from __future__ import annotations

from typing import Any

from agent_core.tools.registry import ToolExecutionContext, ToolSpec
from domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus
from pydantic import BaseModel, ConfigDict, Field


class SourceLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: str = Field(min_length=1, max_length=32)
    source_ref: str = Field(min_length=1, max_length=240)


class EvidenceExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_labels: dict[str, SourceLabel] = Field(default_factory=dict, max_length=24)
    extraction: dict[str, Any]
    unresolved_issues: list[dict[str, Any]] = Field(default_factory=list, max_length=24)


class ProposeEvidenceExtractionCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="propose_evidence_extraction",
            description=(
                "Record a source-grounded Evidence extraction draft after reading the "
                "required Sources. The draft is recoverable and does not publish Evidence."
            ),
            input_model=EvidenceExtractionRequest,
            handler=self.execute,
        )

    async def execute(
        self,
        context: ToolExecutionContext,
        arguments: EvidenceExtractionRequest,
    ) -> ChatToolResult:
        if not arguments.source_labels:
            return ChatToolResult(
                tool_call_id=context.tool_call_id,
                status=ToolResultStatus.FAILED,
                error_code="evidence_source_attribution_missing",
                error_message="Evidence extraction requires at least one Source label.",
            )
        return ChatToolResult(
            tool_call_id=context.tool_call_id,
            status=ToolResultStatus.SUCCEEDED,
            data={
                "source_labels": {
                    label: locator.model_dump()
                    for label, locator in arguments.source_labels.items()
                },
                "extraction": arguments.extraction,
                "unresolved_issues": arguments.unresolved_issues,
                "status": "draft",
            },
            resource_refs=(
                ChatResourceRef(
                    resource_type="evidence_extraction_draft",
                    resource_id=context.tool_call_id or context.operation_id,
                    href=None,
                ),
            ),
        )


__all__ = [
    "EvidenceExtractionRequest",
    "ProposeEvidenceExtractionCapability",
    "SourceLabel",
]
