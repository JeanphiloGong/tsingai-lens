"""SFT Candidate query API."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from agent_training_data.application import workbench_service
from agent_training_data.sft.export_service import build_bundle_for_export, create_export
from agent_training_data.controllers.authorization import TrainingDataExporter, TrainingDataReader
from exceptions import RequestInvalidException
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.file import object_store
from pydantic import BaseModel, ConfigDict
from agent_training_data.repositories.training_data_candidate_repository import (
    training_data_candidate_repository,
)
from agent_training_data.repositories.sft_export_repository import sft_export_repository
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
    task_families: list[str] = []


class SftExportResponse(BaseModel):
    export_id: str
    mode: str
    status: str
    row_count: int
    digest: str | None
    download_expires_at: datetime | None
    error: str | None
    dataset_contract: str


router = APIRouter(tags=["sft-training-data"])
CURRENT_DATASET_CONTRACT = "sft-v1"


def _split(task_id: str) -> str:
    bucket = int.from_bytes(hashlib.sha256(task_id.encode("utf-8")).digest()[:4], "big") % 100
    return "test" if bucket < 10 else "validation" if bucket < 20 else "train"


def _validate_export_filters(request: SftExportRequest) -> None:
    if (
        request.completed_from is not None
        and request.completed_to is not None
        and request.completed_from >= request.completed_to
    ):
        raise RequestInvalidException("invalid time range", data={"code": "invalid_time_range"})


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
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
):
    if completed_from is not None and completed_to is not None and completed_from >= completed_to:
        raise RequestInvalidException("invalid time range", data={"code": "invalid_time_range"})
    if status not in {None, "ready", "excluded", "failed"}:
        raise RequestInvalidException("invalid status", data={"code": "invalid_status"})
    result = await workbench_service.list_workbench_page(
        completed_from=completed_from,
        completed_to=completed_to,
        task_families=tuple(task_families),
        status=status,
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
                    split=_split(row.task_id),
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


@router.post("/sft/exports", response_model=ApiResponse[SftExportResponse])
async def create_sft_export(
    request: SftExportRequest,
    _user: TrainingDataExporter,
):
    _validate_export_filters(request)
    now = datetime.now(UTC)
    async with AsyncSessionLocal.begin() as db:
        export_id = await create_export(
            db,
            filters=request.model_dump(mode="json"),
            completed_from=request.completed_from,
            completed_to=request.completed_to,
            task_families=tuple(request.task_families),
            dataset_version=CURRENT_DATASET_CONTRACT,
            now=now,
        )
        export = await sft_export_repository.read(db, export_id=export_id)
    return make_api_response(
        data=SftExportResponse(
            export_id=export_id,
            mode=export.mode,
            status=export.status,
            row_count=export.row_count,
            digest=export.digest,
            download_expires_at=export.download_expires_at,
            error=export.error,
            dataset_contract=export.dataset_contract,
        )
    )


@router.get("/sft/exports/{export_id}", response_model=ApiResponse[SftExportResponse])
async def read_sft_export(export_id: str, _user: TrainingDataExporter):
    async with AsyncSessionLocal() as db:
        export = await sft_export_repository.read(db, export_id=export_id)
    if export is None:
        raise RequestInvalidException("export not found", data={"code": "export_not_found"})
    return make_api_response(
        data=SftExportResponse(
            export_id=export.export_id,
            mode=export.mode,
            status=export.status,
            row_count=export.row_count,
            digest=export.digest,
            download_expires_at=export.download_expires_at,
            error=export.error,
            dataset_contract=export.dataset_contract,
        )
    )


@router.get("/sft/exports/{export_id}/download")
async def download_sft_export(export_id: str, _user: TrainingDataExporter):
    async with AsyncSessionLocal() as db:
        export = await sft_export_repository.read(db, export_id=export_id)
        if export is None:
            raise RequestInvalidException("export not found", data={"code": "export_not_found"})
        if export.status != "completed":
            raise RequestInvalidException("export not ready", data={"code": "export_not_ready"})
        if export.mode == "object":
            payload = object_store.Store.read(export.artifact_key, export.digest)
        else:
            payload = await build_bundle_for_export(
                db,
                candidate_ids=tuple(export.candidate_ids),
                dataset_version=export.dataset_contract,
            )
    return StreamingResponse(
        iter((payload,)),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{export_id}.zip"'},
    )
