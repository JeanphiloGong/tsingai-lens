"""SFT Candidate query API."""

from __future__ import annotations

import hashlib
from datetime import datetime
from controllers.dependencies.authz import TrainingDataReader
from exceptions import RequestInvalidException
from fastapi import APIRouter, Query
from infra.persistence.database import AsyncSessionLocal
from pydantic import BaseModel, ConfigDict
from repositories.training_data_candidate_repository import (
    training_data_candidate_repository,
)
from utils.response import ApiResponse, make_api_response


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


class SftCandidateListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SftCandidateResponse]
    total_count: int
    offset: int
    limit: int


router = APIRouter(tags=["sft-training-data"])


def _split(task_id: str) -> str:
    bucket = int.from_bytes(hashlib.sha256(task_id.encode("utf-8")).digest()[:4], "big") % 100
    return "test" if bucket < 10 else "validation" if bucket < 20 else "train"


@router.get(
    "/sft/candidates",
    response_model=ApiResponse[SftCandidateListResponse],
)
async def list_sft_candidates(
    _user: TrainingDataReader,
    dataset_version: str = Query(...),
    completed_from: datetime | None = Query(default=None),
    completed_to: datetime | None = Query(default=None),
    task_families: list[str] = Query(default=[]),
    status: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
):
    if dataset_version != "sft-v1":
        raise RequestInvalidException(
            "unsupported dataset version", data={"code": "unsupported_dataset_version"}
        )
    if completed_from is not None and completed_to is not None and completed_from >= completed_to:
        raise RequestInvalidException("invalid time range", data={"code": "invalid_time_range"})
    if status not in {None, "ready", "excluded", "failed"}:
        raise RequestInvalidException("invalid status", data={"code": "invalid_status"})
    async with AsyncSessionLocal() as db:
        page = await training_data_candidate_repository.list_all(
            db,
            completed_from=completed_from,
            completed_to=completed_to,
            task_families=tuple(task_families),
            status=status,
            offset=offset,
            limit=limit,
        )
    return make_api_response(
        data=SftCandidateListResponse(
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
                for row in page.items
            ],
            total_count=page.total_count,
            offset=offset,
            limit=limit,
        )
    )
