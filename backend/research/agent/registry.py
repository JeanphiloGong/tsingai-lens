"""Capabilities registered for the Research Agent."""

from research.agent.tools.workspace import (
    BrowseWorkspacePapersCapability,
    GetWorkspaceContextCapability,
)
from research.agent.tools.document import (
    InspectDocumentSourcesCapability,
    InspectTableCapability,
    ListDocumentProfilesCapability,
    ReadSourceCapability,
    SearchSourcesCapability,
)
from research.agent.capabilities.finding_review import (
    CurateFindingCapability,
    RecordFindingFeedbackCapability,
)
from research.agent.capabilities.finding_authoring import (
    CreateFindingDraftCapability,
    CreateFindingVersionCapability,
)
from research.agent.capabilities.paper_experiment_authoring import (
    CreatePaperExperimentRevisionCapability,
    ProposePaperExperimentDraftCapability,
)
from research.agent.capabilities.objective_analysis import (
    AssessObjectiveQualityCapability,
    ConfirmObjectiveCapability,
    InspectObjectiveAnalysisCapability,
    StartObjectiveAnalysisCapability,
)
from research.agent.capabilities.research_planning import (
    CreateResearchPlanCapability,
    InspectResearchPlansCapability,
    ProposeResearchPlanCapability,
    ReviseResearchPlanCapability,
)
from research.agent.capabilities.evidence_extraction import (
    ProposeEvidenceExtractionCapability,
)
from agent_core.skills.runtime import load_skill_spec
from agent_core.skills.registry import skill_catalog, skill_loader
from agent_core.tools.registry import CapabilityRegistry


_business_specs = tuple(
    capability.spec
    for capability in (
        BrowseWorkspacePapersCapability(),
        GetWorkspaceContextCapability(),
        InspectDocumentSourcesCapability(),
        InspectTableCapability(),
        ListDocumentProfilesCapability(),
        ReadSourceCapability(),
        SearchSourcesCapability(),
        CurateFindingCapability(),
        RecordFindingFeedbackCapability(),
        CreateFindingDraftCapability(),
        CreateFindingVersionCapability(),
        CreatePaperExperimentRevisionCapability(),
        ProposePaperExperimentDraftCapability(),
        AssessObjectiveQualityCapability(),
        ConfirmObjectiveCapability(),
        InspectObjectiveAnalysisCapability(),
        StartObjectiveAnalysisCapability(),
        CreateResearchPlanCapability(),
        InspectResearchPlansCapability(),
        ProposeResearchPlanCapability(),
        ReviseResearchPlanCapability(),
        ProposeEvidenceExtractionCapability(),
    )
)

research_registry = CapabilityRegistry((*_business_specs, load_skill_spec(skill_loader)))


__all__ = ["research_registry"]
