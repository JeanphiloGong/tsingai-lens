from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from controllers.dependencies.auth import get_current_user_id
from document.application.preparation_runner import accept_document_preparation
from document.repositories.document_repository import DocumentPreparationState, DocumentRepo
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from utils.response import ApiResponse, make_api_response


class DocumentPreparationResponse(BaseModel):
    workspace_id: str
    document_id: str
    status: str
    current_stage: str | None = None
    progress_percent: int = Field(ge=0, le=100)
    progress_detail: dict = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    preparation_fingerprint: str | None = None
    input_fingerprint: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


router = APIRouter(prefix="/workspaces", tags=["document-preparation"])


def _response(
    workspace_id: str,
    document_id: str,
    state: DocumentPreparationState,
) -> DocumentPreparationResponse:
    payload = asdict(state)
    for key in ("started_at", "finished_at"):
        value = payload[key]
        payload[key] = value.isoformat() if value is not None else None
    return DocumentPreparationResponse(
        workspace_id=workspace_id,
        document_id=document_id,
        **payload,
    )


@router.post(
    "/{workspace_id}/documents/{document_id}/preparation",
    response_model=ApiResponse[DocumentPreparationResponse],
    summary="Prepare one workspace document",
)
async def prepare_document(
    workspace_id: str,
    document_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
):
    state = await accept_document_preparation(
        workspace_id,
        document_id,
        user_id=user_id,
    )
    return make_api_response(data=_response(workspace_id, document_id, state))


@router.get(
    "/{workspace_id}/documents/{document_id}/preparation",
    response_model=ApiResponse[DocumentPreparationResponse],
    summary="Read one document preparation state",
)
async def read_document_preparation(
    workspace_id: str,
    document_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
):
    from workspace.application import workspace_service

    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    state = await DocumentRepo.read_preparation(workspace_id, document_id)
    return make_api_response(data=_response(workspace_id, document_id, state))


__all__ = ["DocumentPreparationResponse", "router"]
