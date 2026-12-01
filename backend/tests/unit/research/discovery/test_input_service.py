from dataclasses import dataclass

import pytest

from exceptions import RequestInvalidException
from research.discovery.application import input_service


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
