"""Research-facing projection of per-document preparation progress."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from agent_core.tools.registry import ToolExecutionContext, ToolSpec
from workspace.application import workspace_service
from document.repositories.document_repository import DocumentRepo
from agent_core.domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus
from pydantic import BaseModel, ConfigDict
from workspace.repositories.workspace_repository import StoredDocument

_VISIBLE_WARNING_LIMIT = 8
_VISIBLE_FAILURE_LIMIT = 8


class InspectResearchProcessToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InspectResearchProcessCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="inspect_research_process",
            description=(
                "Read the preparation state of each paper in the current workspace. "
                "Report which papers are stored, processing, ready, or failed and the "
                "observable stage of active work. This does not reveal private model "
                "reasoning and does not imply that Objective discovery or analysis ran."
            ),
            handler=self.execute,
            input_model=InspectResearchProcessToolRequest,
        )

    async def execute(
        self,
        context: ToolExecutionContext,
        _arguments: InspectResearchProcessToolRequest,
    ) -> ChatToolResult:
        workspace = await workspace_service.get_workspace_for_user(
            context.workspace_id,
            context.user_id,
        )
        documents = workspace.documents
        states = {
            str(document.document.document_id): await DocumentRepo.read_preparation(
                context.workspace_id,
                str(document.document.document_id),
            )
            for document in documents
        }
        records = tuple(self._document_record(document, states) for document in documents)
        counts = Counter(record["status"] for record in records)
        warnings = self._bounded_texts(
            (warning for state in states.values() for warning in state.warnings),
            limit=_VISIBLE_WARNING_LIMIT,
        )
        failures = self._bounded_texts(
            (error for state in states.values() for error in state.errors),
            limit=_VISIBLE_FAILURE_LIMIT,
        )
        return ChatToolResult(
            tool_call_id=context.tool_call_id,
            status=ToolResultStatus.SUCCEEDED,
            data={
                "workspace_id": context.workspace_id,
                "process": {
                    "status": self._overall_status(counts, len(records)),
                    "document_count": len(records),
                    "counts": {
                        status: counts.get(status, 0)
                        for status in ("stored", "processing", "ready", "partial_success", "failed")
                    },
                    "documents": list(records),
                    "objective_discovery_started": False,
                    "objective_analysis_started": False,
                    "failures": list(failures),
                },
            },
            resource_refs=(
                ChatResourceRef(
                    resource_type="workspace",
                    resource_id=context.workspace_id,
                    href=f"/workspaces/{context.workspace_id}",
                ),
            ),
            warnings=warnings,
        )

    @staticmethod
    def _document_record(
        document: StoredDocument,
        states: Mapping[str, Any],
    ) -> dict[str, Any]:
        document_id = str(document.document.document_id or "")
        state = states[document_id]
        return {
            "document_id": document_id,
            "filename": str(document.document.filename or "")[:300],
            "status": state.status,
            "stage": state.current_stage,
            "progress_percent": state.progress_percent,
        }

    @staticmethod
    def _overall_status(counts: Counter[str], total: int) -> str:
        if total == 0:
            return "empty"
        if counts.get("processing"):
            return "processing"
        if counts.get("ready") == total:
            return "ready"
        if counts.get("failed") and not counts.get("ready"):
            return "attention_required"
        if counts.get("ready"):
            return "partial_ready"
        return "not_started"

    @staticmethod
    def _bounded_texts(values: Any, *, limit: int) -> tuple[str, ...]:
        return tuple(text[:500] for value in values if (text := str(value).strip()))[:limit]


__all__ = [
    "InspectResearchProcessToolRequest",
    "InspectResearchProcessCapability",
]
