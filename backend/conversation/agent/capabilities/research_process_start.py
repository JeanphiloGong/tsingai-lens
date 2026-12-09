"""User-approved handoff to the canonical workspace research process."""

from __future__ import annotations

from dataclasses import asdict

from agent_core.tools.registry import (
    ToolExecutionContext,
    ToolSpec,
)
from workspace.application import workspace_service
from document.application.preparation_runner import accept_document_preparation
from agent_core.domain.chat import ChatResourceRef, ChatToolResult, ToolResultStatus
from pydantic import BaseModel, ConfigDict, Field


class StartResearchProcessToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_ids: list[str] = Field(default_factory=list)


class StartResearchProcessCapability:
    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="start_research_process",
            description=(
                "Start the canonical literature-workspace research process after the "
                "researcher explicitly approves it. Use this for a workspace whose "
                "uploaded papers need to be prepared, classified by paper type and role, "
                "screened into a lightweight Paper Map, and synthesized into candidate "
                "research questions. This queues background work and returns immediately. "
                "It does not confirm an Objective, perform Objective-specific Evidence "
                "extraction, or publish a Finding. Use inspect_research_process afterward "
                "to read progress."
            ),
            handler=self.execute,
            requires_approval=True,
            input_model=StartResearchProcessToolRequest,
        )


    async def execute(
        self,
        context: ToolExecutionContext,
        arguments: StartResearchProcessToolRequest,
    ) -> ChatToolResult:
        workspace = await workspace_service.get_workspace_for_user(
            context.workspace_id,
            context.user_id,
        )
        documents = workspace.documents
        if not documents:
            return ChatToolResult(
                tool_call_id=context.tool_call_id,
                status=ToolResultStatus.FAILED,
                error_code="workspace_has_no_papers",
                error_message=(
                    "Upload at least one paper before starting literature analysis."
                ),
            )
        available_ids = {str(document.document.document_id or "") for document in documents}
        requested_ids = tuple(
            dict.fromkeys(
                str(document_id).strip()
                for document_id in arguments.document_ids
                if str(document_id).strip()
            )
        )
        selected_ids = requested_ids or tuple(
            str(document.document.document_id or "") for document in documents
        )
        missing_ids = [
            document_id for document_id in selected_ids if document_id not in available_ids
        ]
        if missing_ids:
            return ChatToolResult(
                tool_call_id=context.tool_call_id,
                status=ToolResultStatus.FAILED,
                error_code="document_not_found",
                error_message=(
                    "The selected document is not part of this workspace: "
                    + ", ".join(missing_ids)
                ),
            )
        preparations = []
        for document_id in selected_ids:
            preparations.append(
                await accept_document_preparation(
                    context.workspace_id,
                    document_id,
                    user_id=context.user_id,
                )
            )
        observations = []
        for preparation in preparations:
            observation = asdict(preparation)
            for key in ("started_at", "finished_at"):
                value = observation[key]
                observation[key] = value.isoformat() if value is not None else None
            observations.append(observation)
        scope_is_workspace = not requested_ids
        return ChatToolResult(
            tool_call_id=context.tool_call_id,
            status=ToolResultStatus.QUEUED,
            data={
                "workspace_id": context.workspace_id,
                "document_ids": list(selected_ids),
                "preparations": tuple(observations),
                "research_scope": "document_preparation",
                "objective_discovery_started": False,
                "objective_analysis_started": False,
            },
            resource_refs=tuple(
                ChatResourceRef(
                    resource_type="document_preparation",
                    resource_id=document_id,
                    href=f"/workspaces/{context.workspace_id}",
                )
                for document_id in selected_ids
            ),
            warnings=(
                (
                    f"No document scope was supplied; all {len(selected_ids)} paper(s) "
                    "in the workspace were queued for preparation.",
                )
                if scope_is_workspace
                else ()
            ),
        )


__all__ = [
    "StartResearchProcessToolRequest",
    "StartResearchProcessCapability",
]
