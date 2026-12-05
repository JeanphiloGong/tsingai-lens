from __future__ import annotations

from workspace.application import workspace_service
from exceptions import ResourceConflictException, ResourceNotFoundException
from research.repositories.objective_repository import ObjectiveRepo
from research.analysis_selection.domain.scope import ScopePreview, screen_objective_scope
from research.discovery.repositories.paper_map_repository import PaperMapRepo


class ResearchObjectiveNotFoundError(ResourceNotFoundException):
    """The Objective is not visible in the requested Workspace."""

    def __init__(self, workspace_id: str, objective_id: str) -> None:
        super().__init__(
            f"research objective not found: {workspace_id}/{objective_id}",
            data={
                "code": "research_objective_not_found",
                "workspace_id": workspace_id,
                "objective_id": objective_id,
            },
        )


class ObjectiveScopeNotReadyError(ResourceConflictException):
    """No Paper Map is available for Scope screening."""

    def __init__(self, workspace_id: str, objective_id: str) -> None:
        super().__init__(
            f"objective paper scope not ready: {workspace_id}",
            data={
                "code": "objective_scope_not_ready",
                "workspace_id": workspace_id,
                "objective_id": objective_id,
            },
        )


async def preview_objective_scope(
    workspace_id: str,
    objective_id: str,
    *,
    user_id: str,
) -> ScopePreview:
    """Screen every current Workspace Paper Map for one Objective."""

    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    objective = await ObjectiveRepo.read_objective(workspace_id, objective_id)
    if objective is None:
        raise ResearchObjectiveNotFoundError(workspace_id, objective_id)
    paper_maps = await PaperMapRepo.list_workspace(workspace_id)
    if not paper_maps:
        raise ObjectiveScopeNotReadyError(workspace_id, objective_id)
    return screen_objective_scope(paper_maps, objective=objective)
