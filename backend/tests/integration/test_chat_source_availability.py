"""Source tools use the real workspace lookup to distinguish unavailable papers."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from research.agent.tools.document import InspectDocumentSourcesCapability, InspectTableCapability
from document.repositories.document_repository import DocumentRepo
from agent_core.tools.registry import ToolExecutionContext
from document.application.source_reading import (
    InspectDocumentSourcesToolRequest,
    InspectTableToolRequest,
)
from document.domain.document import Document
from workspace.repositories.workspace_repository import StoredDocument
from research.agent.tools.document import ReadSourceCapability, ReadSourceInput, SearchSourcesCapability, SearchSourcesInput


pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("state", ["missing", "unprepared", "database_failure"])
@pytest.mark.parametrize("capability,arguments", [
    (ReadSourceCapability, ReadSourceInput(
        document_id="paper", source_kind="text_window", source_ref="methods",
    )),
    (InspectDocumentSourcesCapability, InspectDocumentSourcesToolRequest(document_id="paper")),
    (InspectTableCapability, InspectTableToolRequest(document_id="paper", table_ref="table")),
    (SearchSourcesCapability, SearchSourcesInput(document_ids=["paper"], query="HIP")),
])
async def test_source_availability_uses_real_workspace_lookup(
    state,
    capability,
    arguments,
    workspace_service,
    monkeypatch,
    *,
    workspace_files,
):
    workspace = await workspace_service.create_workspace(
        "LPBF source inspection", owner_user_id="local-user",
    )
    workspace_id = workspace.workspace.workspace_id
    if state == "unprepared":
        await workspace_service.WorkspaceRepo.add_documents(
            workspace_id,
            (StoredDocument(
                document=Document(
                    document_id="paper", filename="lpbf.pdf", sha256="a" * 64,
                    media_type="application/pdf", size_bytes=100,
                ),
                storage_key=f"{workspace_id}/input/paper",
                created_at=workspace.created_at,
            ),),
            updated_at=workspace.updated_at,
        )
    failure = OperationalError("SELECT document", None, RuntimeError("database unavailable"))
    context = ToolExecutionContext(
        operation_id="operation", task_id="chat", user_id="local-user",
        workspace_id=workspace_id, tool_call_id="read",
    )
    handler = capability()
    if state == "database_failure":
        method = "list" if isinstance(handler, SearchSourcesCapability) else "read"
        monkeypatch.setattr(DocumentRepo, method, AsyncMock(side_effect=failure))
        with pytest.raises(OperationalError) as raised:
            await handler.execute(context, arguments)
        assert raised.value is failure
        return
    result = await handler.execute(context, arguments)
    if isinstance(handler, SearchSourcesCapability):
        assert result.status == "succeeded"
        assert result.data["candidates"] == []
        return
    assert result.error_code == (
        "document_not_found" if state == "missing" else "document_sources_not_ready"
    )
    assert result.data["missing_document_ids"] == (["paper"] if state == "missing" else [])
    assert result.data["unprepared_document_ids"] == (["paper"] if state == "unprepared" else [])
