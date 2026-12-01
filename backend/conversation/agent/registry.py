"""Capabilities available to the user-facing Conversation Agent."""

from agent_core.tools.registry import CapabilityRegistry
from conversation.agent.tools.objective import CreateObjectiveCandidateCapability
from conversation.agent.capabilities.objective_derivation import DeriveObjectiveCapability
from conversation.agent.capabilities.objective_proposal import ProposeObjectiveDraftsCapability
from conversation.agent.capabilities.published_findings import (
    InspectPublishedFindingCapability,
    QueryPublishedFindingsCapability,
)
from conversation.agent.capabilities.research_process import InspectResearchProcessCapability
from conversation.agent.capabilities.research_process_start import StartResearchProcessCapability
from conversation.agent.capabilities.research_scope import PreviewResearchScopeCapability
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
            ProposeObjectiveDraftsCapability(),
            CreateObjectiveCandidateCapability(),
            DeriveObjectiveCapability(),
            InspectPublishedFindingCapability(),
            QueryPublishedFindingsCapability(),
            InspectResearchProcessCapability(),
            StartResearchProcessCapability(),
            PreviewResearchScopeCapability(),
        )
    )
)


__all__ = ["conversation_registry"]
