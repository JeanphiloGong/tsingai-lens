from __future__ import annotations

from workspace.application import workspace_service
from research.repositories.objective_repository import ObjectiveRepo
from exceptions import ResourceNotFoundException


async def read_objective_detail(
    workspace_id: str,
    objective_id: str,
    *,
    user_id: str,
):
    """Read one complete Objective projection after Workspace authorization."""

    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    record = await ObjectiveRepo.read_objective_record(workspace_id, objective_id)
    if record is None:
        raise ResourceNotFoundException(
            data={"code": "objective_not_found", "workspace_id": workspace_id, "objective_id": objective_id}
        )
    return record
