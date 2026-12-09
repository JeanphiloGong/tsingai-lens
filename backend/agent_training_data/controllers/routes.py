"""SFT Candidate query API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from agent_training_data.application import workbench_service
from agent_training_data.common.trace import split_for_task
from agent_training_data.sft import export_service
from agent_training_data.controllers.authorization import TrainingDataExporter, TrainingDataReader
from exceptions import RequestInvalidException
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from agent_training_data.repositories.training_data_candidate_repository import (
    training_data_candidate_repository,
)
from http_api.response import ApiResponse, make_api_response


class SftCandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    candidate_id: str
    task_id: str
    output_id: str
    task_family: str | None
    completed_at: datetime
    feedback: list[dict]
    annotation: dict | None
    decision: dict | None
    split: str


class SftSummaryResponse(BaseModel):
    waiting_count: int
    processed_count: int
    failed_count: int
    exportable_count: int


class SftCandidateListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: SftSummaryResponse
    items: list[SftCandidateResponse]
    total_count: int
    offset: int
    limit: int


class SftOperationDetail(BaseModel):
    operation_id: str
    name: str
    status: str
    summary: str | None
    safe_output: str | None
    artifacts: list[dict]


class SftCandidateDetailResponse(BaseModel):
    candidate_id: str
    task_id: str
    output_id: str
    task_family: str | None
    completed_at: datetime
    processing_state: str
    split: str
    feedback: list[dict]
    annotation: dict | None
    decision: dict | None
    messages: list[dict]
    operations: list[SftOperationDetail]
    citations: list[dict]


class SftExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    completed_from: datetime | None = None
    completed_to: datetime | None = None
    task_families: list[str] = Field(default_factory=list)
    status: str | None = None
    candidate_ids: list[str] = Field(default_factory=list, max_length=25)


class SftExportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    export_id: str
    mode: str
    status: str
    row_count: int
    digest: str | None
    download_expires_at: datetime | None
    error: str | None
    dataset_contract: str


class SftExportPreviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    exportable_count: int
    split_counts: dict[str, int]
    estimated_bytes: int
    dataset_contract: str


router = APIRouter(tags=["sft-training-data"])


def _validate_time_range(
    completed_from: datetime | None,
    completed_to: datetime | None,
) -> None:
    if (
        completed_from is not None
        and completed_to is not None
        and completed_from.replace(tzinfo=completed_from.tzinfo or UTC)
        >= completed_to.replace(tzinfo=completed_to.tzinfo or UTC)
    ):
        raise RequestInvalidException("invalid time range", data={"code": "invalid_time_range"})


def _validate_candidate_status(status: str | None) -> None:
    if status not in {None, "ready", "excluded", "failed"}:
        raise RequestInvalidException("invalid status", data={"code": "invalid_status"})


@router.get(
    "/sft/candidates",
    response_model=ApiResponse[SftCandidateListResponse],
)
async def list_sft_candidates(
    _user: TrainingDataReader,
    completed_from: datetime | None = Query(default=None),
    completed_to: datetime | None = Query(default=None),
    task_families: list[str] = Query(default=[]),
    status: str | None = Query(default=None),
    sort: Literal["oldest", "newest"] = Query(default="oldest"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
):
    _validate_time_range(completed_from, completed_to)
    _validate_candidate_status(status)
    result = await workbench_service.list_workbench_page(
        completed_from=completed_from,
        completed_to=completed_to,
        task_families=tuple(task_families),
        status=status,
        newest_first=sort == "newest",
        offset=offset,
        limit=limit,
    )
    return make_api_response(
        data=SftCandidateListResponse(
            summary=SftSummaryResponse(
                waiting_count=result.summary.waiting_count,
                processed_count=result.summary.processed_count,
                failed_count=result.summary.failed_count,
                exportable_count=result.summary.exportable_count,
            ),
            items=[
                SftCandidateResponse(
                    candidate_id=row.candidate_id,
                    task_id=row.task_id,
                    output_id=row.output_id,
                    task_family=row.task_family,
                    completed_at=row.completed_at,
                    feedback=row.feedback or [],
                    annotation=row.annotation,
                    decision=row.decision,
                    split=split_for_task(row.task_id),
                )
                for row in result.page.items
            ],
            total_count=result.page.total_count,
            offset=offset,
            limit=limit,
        )
    )


@router.get(
    "/sft/candidates/{candidate_id}",
    response_model=ApiResponse[SftCandidateDetailResponse],
)
async def read_sft_candidate(
    candidate_id: str,
    _user: TrainingDataReader,
):
    detail = await training_data_candidate_repository.read_detail(
        candidate_id=candidate_id,
    )
    if detail is None:
        raise RequestInvalidException(
            "candidate not found",
            data={"code": "candidate_not_found"},
        )
    return make_api_response(
        data=SftCandidateDetailResponse(
            candidate_id=detail.candidate_id,
            task_id=detail.task_id,
            output_id=detail.output_id,
            task_family=detail.task_family,
            completed_at=detail.completed_at,
            processing_state=detail.processing_state,
            split=detail.split,
            feedback=list(detail.feedback),
            annotation=detail.annotation,
            decision=detail.decision,
            messages=list(detail.messages),
            operations=[
                SftOperationDetail(
                    operation_id=operation.operation_id,
                    name=operation.name,
                    status=operation.status,
                    summary=operation.summary,
                    safe_output=operation.safe_output,
                    artifacts=list(operation.artifacts),
                )
                for operation in detail.operations
            ],
            citations=list(detail.citations),
        )
    )


@router.get(
    "/sft/exports/preview",
    response_model=ApiResponse[SftExportPreviewResponse],
)
async def preview_sft_export(
    _user: TrainingDataExporter,
    completed_from: datetime | None = Query(default=None),
    completed_to: datetime | None = Query(default=None),
    task_families: list[str] = Query(default=[]),
    status: str | None = Query(default=None),
    candidate_ids: list[str] = Query(default=[], max_length=25),
):
    _validate_time_range(completed_from, completed_to)
    _validate_candidate_status(status)
    preview = await export_service.preview_export(
        completed_from=completed_from,
        completed_to=completed_to,
        task_families=tuple(task_families),
        status=status,
        candidate_ids=tuple(candidate_ids),
    )
    return make_api_response(data=SftExportPreviewResponse.model_validate(preview))


@router.post("/sft/exports", response_model=ApiResponse[SftExportResponse])
async def create_sft_export(
    request: SftExportRequest,
    _user: TrainingDataExporter,
):
    _validate_time_range(request.completed_from, request.completed_to)
    _validate_candidate_status(request.status)
    export = await export_service.create_export(
        filters=request.model_dump(mode="json"),
        completed_from=request.completed_from,
        completed_to=request.completed_to,
        task_families=tuple(request.task_families),
        status=request.status,
        candidate_ids=tuple(request.candidate_ids),
    )
    return make_api_response(data=SftExportResponse.model_validate(export))


@router.get("/sft/exports/{export_id}", response_model=ApiResponse[SftExportResponse])
async def read_sft_export(export_id: str, _user: TrainingDataExporter):
    export = await export_service.read_export(export_id)
    if export is None:
        raise RequestInvalidException("export not found", data={"code": "export_not_found"})
    return make_api_response(data=SftExportResponse.model_validate(export))


@router.get("/sft/exports/{export_id}/download")
async def download_sft_export(export_id: str, _user: TrainingDataExporter):
    payload = await export_service.download_export(export_id)
    return StreamingResponse(
        iter((payload,)),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{export_id}.zip"'},
    )
