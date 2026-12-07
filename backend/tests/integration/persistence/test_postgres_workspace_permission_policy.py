from __future__ import annotations

import pytest

from exceptions import ResourceConflictException, ResourceNotFoundException
from workspace.domain.workspace import Workspace
from workspace.repositories.workspace_repository import (
    StoredWorkspace,
    WorkspaceRepository,
)

pytestmark = pytest.mark.anyio


def _workspace(workspace_id: str, owner_user_id: str = "user_a") -> StoredWorkspace:
    return StoredWorkspace(
        workspace=Workspace(
            workspace_id=workspace_id,
            owner_user_id=owner_user_id,
            name="Permission policy workspace",
            description=None,
            status="idle",
        ),
        created_at="2026-08-27T00:00:00+00:00",
        updated_at="2026-08-27T00:00:00+00:00",
    )


async def test_workspace_permission_policy_defaults_and_updates(
    postgres_session_factory,
) -> None:
    repository = WorkspaceRepository()
    workspace = _workspace("col_permission_policy")
    await repository.add_workspace(workspace)

    initial = await repository.read_agent_permission_policy(
        workspace_id=workspace.workspace.workspace_id,
        owner_user_id="user_a",
    )
    assert initial.mode == "auto"
    assert initial.revision == 1
    assert initial.updated_by is None
    assert initial.updated_at is None

    updated = await repository.update_agent_permission_policy(
        workspace_id=workspace.workspace.workspace_id,
        owner_user_id="user_a",
        mode="confirm",
        expected_revision=1,
    )
    assert updated.mode == "confirm"
    assert updated.revision == 2
    assert updated.updated_by == "user_a"
    assert updated.updated_at is not None


async def test_workspace_permission_policy_rejects_stale_revision(
    postgres_session_factory,
) -> None:
    repository = WorkspaceRepository()
    workspace = _workspace("col_permission_conflict")
    await repository.add_workspace(workspace)
    await repository.update_agent_permission_policy(
        workspace_id=workspace.workspace.workspace_id,
        owner_user_id="user_a",
        mode="confirm",
        expected_revision=1,
    )

    with pytest.raises(
        ResourceConflictException,
        match="Workspace Agent permission policy is stale",
    ) as error:
        await repository.update_agent_permission_policy(
            workspace_id=workspace.workspace.workspace_id,
            owner_user_id="user_a",
            mode="read_only",
            expected_revision=1,
        )

    assert error.value.data == {
        "code": "workspace_permission_policy_conflict",
        "current_revision": 2,
    }


async def test_workspace_permission_policy_is_owner_scoped(
    postgres_session_factory,
) -> None:
    repository = WorkspaceRepository()
    workspace = _workspace("col_permission_private")
    await repository.add_workspace(workspace)

    with pytest.raises(ResourceNotFoundException):
        await repository.read_agent_permission_policy(
            workspace_id=workspace.workspace.workspace_id,
            owner_user_id="user_b",
        )

    with pytest.raises(ResourceNotFoundException):
        await repository.update_agent_permission_policy(
            workspace_id=workspace.workspace.workspace_id,
            owner_user_id="user_b",
            mode="confirm",
            expected_revision=1,
        )
