from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from exceptions import RequestInvalidException
from research.discovery.application import discovery_service, input_service


@pytest.fixture
def anyio_backend():
    return "asyncio"


@dataclass(frozen=True)
class Preparation:
    status: str
    preparation_fingerprint: str | None


@pytest.mark.anyio
async def test_resolve_prepared_inputs_preserves_scope_order(monkeypatch):
    records = {
        "doc-a": Preparation("ready", "fp-a"),
        "doc-b": Preparation("ready", "fp-b"),
    }

    async def read_preparation(workspace_id, document_id):
        assert workspace_id == "workspace-1"
        return records[document_id]

    monkeypatch.setattr(input_service.DocumentRepo, "read_preparation", read_preparation)

    result = await input_service.resolve_prepared_document_inputs(
        "workspace-1",
        ("doc-b", "doc-a"),
    )

    assert tuple(item.document_id for item in result) == ("doc-b", "doc-a")
    assert tuple(item.preparation_fingerprint for item in result) == ("fp-b", "fp-a")


@pytest.mark.anyio
async def test_resolve_prepared_inputs_rejects_duplicate_documents():
    with pytest.raises(RequestInvalidException) as error:
        await input_service.resolve_prepared_document_inputs(
            "workspace-1",
            ("doc-a", "doc-a"),
        )

    assert error.value.data["code"] == "document_selection_duplicate"


@pytest.mark.anyio
async def test_discovery_checks_selected_profiles_before_creating_work_and_at_execution(monkeypatch):
    authorize = AsyncMock()
    accept = AsyncMock(side_effect=AssertionError("incomplete selection was submitted"))
    monkeypatch.setattr(discovery_service.workspace_service, "get_workspace_for_user", authorize)
    monkeypatch.setattr(discovery_service.work_items, "accept", accept)
    monkeypatch.setattr(
        input_service.DocumentRepo, "read_preparation",
        AsyncMock(return_value=Preparation("ready", "prepared")),
    )
    current = SimpleNamespace(document_id="current")
    profiles = AsyncMock(return_value=(current,))
    monkeypatch.setattr(input_service.ProfileRepo, "list_workspace", profiles)
    with pytest.raises(input_service.ResearchObjectivesNotReadyError) as error:
        await discovery_service.start_objective_discovery(
            "workspace-1", ("older", "current"), user_id="owner"
        )
    assert error.value.data["code"] == "research_objectives_not_ready"
    authorize.assert_awaited_once_with("workspace-1", "owner")
    profiles.assert_awaited_once_with("workspace-1", ("current", "older"))
    accept.assert_not_awaited()

    selected = ("current",)
    assert await input_service.require_document_profiles("workspace-1", selected) == {"current": current}
    inputs = await input_service.resolve_prepared_document_inputs("workspace-1", selected)
    profiles.return_value = ()
    with pytest.raises(input_service.ResearchObjectivesNotReadyError):
        await input_service.load_source_inputs("workspace-1", document_inputs=inputs)
