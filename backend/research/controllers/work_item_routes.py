from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from controllers.dependencies.auth import get_current_user_id
from research.repositories.work_item_repository import WorkItemRepository
from utils.response import ApiResponse, make_api_response

router = APIRouter(tags=["research-work-items"])
work_items = WorkItemRepository()
UserId = Annotated[str, Depends(get_current_user_id)]


class IntakeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    document_ids: list[str] = Field(default_factory=list)


class ScopeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    work_item_id: str
    workspace_id: str
    title: str
    kind: str
    current_stage: str
    document_ids: list[str]


class WorkItemDetailResponse(ScopeResponse):
    status: str
    objective_id: str | None
    parent_work_item_id: str | None
    input_revision_ids: list[str]
    output_revision_ids: list[str]
    task_ids: list[str]
    requires_user_confirmation: bool
    blocked_reason: str | None
    revision: int


@router.post("/workspaces/{workspace_id}/research-work-items", response_model=ApiResponse[ScopeResponse])
async def accept_scope(workspace_id: str, request: IntakeRequest, user_id: UserId):
    scope = await work_items.accept(
        workspace_id=workspace_id,
        user_id=user_id,
        title=request.title,
        document_ids=request.document_ids,
    )
    return make_api_response(data=ScopeResponse.model_validate(scope))


@router.get(
    "/research-work-items/{work_item_id}",
    response_model=ApiResponse[WorkItemDetailResponse],
)
async def reopen_scope(work_item_id: str, user_id: UserId):
    detail = await work_items.read_detail(work_item_id=work_item_id, user_id=user_id)
    return make_api_response(data=WorkItemDetailResponse.model_validate(detail))
