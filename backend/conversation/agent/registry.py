"""Capabilities available to the user-facing Conversation Agent."""

from agent_core.tools.registry import CapabilityRegistry
from agent_core.capabilities.execution_plan import UpdateExecutionPlanCapability
from conversation.agent.tools.objective import CreateObjectiveCandidateCapability
from conversation.agent.capabilities.objective_proposal import ProposeObjectiveDraftsCapability
from conversation.agent.capabilities.research_scope import PreviewResearchScopeCapability
from conversation.agent.capabilities.research_process import InspectResearchProcessCapability
from conversation.agent.capabilities.research_process_start import StartResearchProcessCapability
from research.agent.tools.document import (
    InspectDocumentSourcesCapability,
    InspectTableCapability,
    ListDocumentProfilesCapability,
    ReadSourceCapability,
    SearchSourcesCapability,
)
from research.agent.tools.workspace import (
    BrowseWorkspacePapersCapability,
    GetWorkspaceContextCapability,
)


conversation_registry = CapabilityRegistry(
    tuple(
        capability.spec
        for capability in (
            BrowseWorkspacePapersCapability(),
            GetWorkspaceContextCapability(),
            InspectDocumentSourcesCapability(),
            InspectTableCapability(),
            ListDocumentProfilesCapability(),
            ReadSourceCapability(),
            SearchSourcesCapability(),
            PreviewResearchScopeCapability(),
            ProposeObjectiveDraftsCapability(),
            CreateObjectiveCandidateCapability(),
            InspectResearchProcessCapability(),
            StartResearchProcessCapability(),
            UpdateExecutionPlanCapability(),
        )
    )
)


__all__ = ["conversation_registry"]
