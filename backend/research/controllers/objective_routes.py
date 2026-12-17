from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from workspace.application import workspace_service
from research.repositories.objective_repository import ObjectiveRepo
from research.repositories.work_item_repository import WorkItemRepository
from research.analysis_selection.application import scope_service
from research.application.objectives import (
    objective_query_service as objective_detail_service,
)
from research.discovery.application.discovery_service import start_objective_discovery
from research.controllers.objective_schemas import (
    ObjectiveDetailResponse,
    ObjectiveScopeResponse,
    PaginatedObjectiveListResponse,
)
from http_api.authentication import get_current_user_id
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from http_api.response import ApiResponse, make_api_response


class DocumentSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: list[str] = Field(min_length=1)


research_objective_router = APIRouter(
    prefix="/workspaces", tags=["research-objectives"]
)


@research_objective_router.post(
    "/{workspace_id}/objective-discovery",
    response_model=ApiResponse[dict],
    summary="Queue research question formation from selected ready documents",
)
async def discover_workspace_objectives(
    workspace_id: str,
    payload: DocumentSelectionRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> Response:
    scope = await start_objective_discovery(
        workspace_id, tuple(payload.document_ids), user_id=user_id
    )
    return make_api_response(
        data={
            "work_item_id": scope.work_item_id,
            "workspace_id": scope.workspace_id,
            "kind": scope.kind,
            "status": scope.status,
            "current_stage": scope.current_stage,
            "revision": scope.revision,
            "document_ids": list(scope.document_ids),
        }
    )


@research_objective_router.get(
    "/{workspace_id}/objectives",
    response_model=ApiResponse[PaginatedObjectiveListResponse],
    summary="List workspace research objectives",
)
async def list_workspace_objectives(
    workspace_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    offset: int = Query(default=0, ge=0),
    limit: int | None = Query(default=None, ge=1, le=100),
) -> Response:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    objectives = await ObjectiveRepo.list_objective_records(workspace_id)
    ranked_objectives = list(objectives)
    page = (
        ranked_objectives[offset:]
        if limit is None
        else ranked_objectives[offset : offset + limit]
    )
    progress = await WorkItemRepository.objective_progress(
        workspace_id=workspace_id,
        user_id=user_id,
        objective_ids=tuple(item.objective.objective_id for item in page),
    )
    return make_api_response(
        meta={"objective_work_items": progress} if progress else None,
        data=PaginatedObjectiveListResponse(
            workspace_id=workspace_id,
            objectives=[
                {
                    "objective_id": item.objective.objective_id,
                    "rank": item.objective.rank or 1,
                    "question": item.objective.question,
                    "material_scope": list(item.objective.material_scope),
                    "variables": list(item.objective.variables),
                    "outcomes": list(item.objective.outcomes),
                    "requested_comparator": item.objective.requested_comparator,
                    "seed_document_ids": list(item.objective.seed_document_ids),
                    "origin": item.objective.origin,
                    "confirmation_status": item.objective.confirmation_status,
                    "active_analysis_version": item.objective.active_analysis_version,
                    "published_analysis_version": item.objective.published_analysis_version,
                }
                for item in page
            ],
            offset=offset,
            limit=limit,
            total=len(ranked_objectives),
        ),
    )


@research_objective_router.get(
    "/{workspace_id}/objectives/{objective_id}",
    response_model=ApiResponse[ObjectiveDetailResponse],
    summary="Read one research objective",
)
async def get_workspace_objective(
    workspace_id: str,
    objective_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> Response:
    record = await objective_detail_service.read_objective_detail(
        workspace_id,
        objective_id,
        user_id=user_id,
    )
    objective = record.objective
    progress = await WorkItemRepository.objective_progress(
        workspace_id=workspace_id,
        user_id=user_id,
        objective_ids=(objective_id,),
    )
    return make_api_response(
        meta={"objective_work_items": progress} if progress else None,
        data=ObjectiveDetailResponse(
            **asdict(objective),
            created_at=record.created_at.isoformat() if record.created_at else None,
            updated_at=record.updated_at.isoformat() if record.updated_at else None,
        ),
    )


@research_objective_router.get(
    "/{workspace_id}/objectives/{objective_id}/scope",
    response_model=ApiResponse[ObjectiveScopeResponse],
    summary="Preview the workspace paper scope for one research objective",
)
async def preview_workspace_objective_scope(
    workspace_id: str,
    objective_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> Response:
    preview = await scope_service.preview_objective_scope(
        workspace_id, objective_id, user_id=user_id
    )
    return make_api_response(
        data=ObjectiveScopeResponse(
            workspace_id=workspace_id,
            objective_id=objective_id,
            counts=preview.counts,
            recommended_document_ids=list(preview.recommended_document_ids),
            review_document_ids=list(preview.review_document_ids),
            excluded_document_ids=list(preview.excluded_document_ids),
            decisions=[asdict(item) for item in preview.decisions],
        )
    )
