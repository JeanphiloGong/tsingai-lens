"""Business tools registered for the research Task runner."""

from pathlib import Path

from agent.tools.workspace import (
    BrowseWorkspacePapersCapability,
    GetWorkspaceContextCapability,
)
from agent.tools.document import (
    InspectDocumentSourcesCapability,
    InspectTableCapability,
    ListDocumentProfilesCapability,
    ReadSourceCapability,
    SearchSourcesCapability,
)
from agent.capabilities.finding_review import (
    CurateFindingCapability,
    RecordFindingFeedbackCapability,
)
from agent.capabilities.finding_authoring import (
    CreateFindingDraftCapability,
    CreateFindingVersionCapability,
)
from agent.capabilities.paper_experiment_authoring import (
    CreatePaperExperimentRevisionCapability,
    ProposePaperExperimentDraftCapability,
)
from agent.capabilities.objective_proposal import (
    ProposeObjectiveDraftsCapability,
)
from agent.tools.objective import (
    CreateObjectiveCandidateCapability,
)
from agent.capabilities.objective_derivation import (
    DeriveObjectiveCapability,
)
from agent.capabilities.objective_analysis import (
    AssessObjectiveQualityCapability,
    ConfirmObjectiveCapability,
    InspectObjectiveAnalysisCapability,
    StartObjectiveAnalysisCapability,
)
from agent.capabilities.published_findings import (
    InspectPublishedFindingCapability,
    QueryPublishedFindingsCapability,
)
from agent.capabilities.research_process import (
    InspectResearchProcessCapability,
)
from agent.capabilities.research_process_start import (
    StartResearchProcessCapability,
)
from agent.capabilities.research_planning import (
    CreateResearchPlanCapability,
    InspectResearchPlansCapability,
    ProposeResearchPlanCapability,
    ReviseResearchPlanCapability,
)
from agent.capabilities.research_scope import (
    PreviewResearchScopeCapability,
)
from agent.skills.catalog import SkillCatalog, system_catalog
from agent.skills.loader import SkillLoader
from agent.skills.runtime import load_skill_spec
from agent.tools.registry import CapabilityRegistry


skill_catalog: SkillCatalog = system_catalog()
skill_root = Path(__file__).resolve().parents[1] / "skills"
skill_loader = SkillLoader(root=skill_root, catalog=skill_catalog)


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
        ProposeObjectiveDraftsCapability(),
        CreateObjectiveCandidateCapability(),
        DeriveObjectiveCapability(),
        AssessObjectiveQualityCapability(),
        ConfirmObjectiveCapability(),
        InspectObjectiveAnalysisCapability(),
        StartObjectiveAnalysisCapability(),
        InspectPublishedFindingCapability(),
        QueryPublishedFindingsCapability(),
        InspectResearchProcessCapability(),
        StartResearchProcessCapability(),
        CreateResearchPlanCapability(),
        InspectResearchPlansCapability(),
        ProposeResearchPlanCapability(),
        ReviseResearchPlanCapability(),
        PreviewResearchScopeCapability(),
    )
)

registry = CapabilityRegistry((*_business_specs, load_skill_spec(skill_loader)))
