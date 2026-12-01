"""SFT Candidate query API."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Annotated

from controllers.dependencies.auth import get_current_user_id
from exceptions import RequestInvalidException
from fastapi import APIRouter, Depends, Query
from infra.persistence.database import AsyncSessionLocal
from pydantic import BaseModel, ConfigDict, Field
from repositories.training_data_candidate_repository import (
    CandidateQueryPage,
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
    processing_count: int
    next_cursor: str | None


router = APIRouter(tags=["sft-training-data"])


def _decode_cursor(value: str | None) -> tuple[datetime, str] | None:
    if not value:
        return None
    try:
        decoded = json.loads(base64.urlsafe_b64decode(value.encode()).decode())
        return datetime.fromisoformat(decoded[0]), str(decoded[1])
    except (ValueError, TypeError, IndexError, json.JSONDecodeError) as exc:
        raise RequestInvalidException("invalid cursor", data={"code": "invalid_cursor"}) from exc


def _encode_cursor(value: tuple[datetime, str] | None) -> str | None:
    if value is None:
        return None
    raw = json.dumps([value[0].isoformat(), value[1]], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _split(task_id: str) -> str:
    bucket = int.from_bytes(hashlib.sha256(task_id.encode("utf-8")).digest()[:4], "big") % 100
    return "test" if bucket < 10 else "validation" if bucket < 20 else "train"


@router.get(
    "/workspaces/{workspace_id}/sft/candidates",
    response_model=ApiResponse[SftCandidateListResponse],
)
async def list_sft_candidates(
    workspace_id: str,
    user_id: Annotated[str, Depends(get_current_user_id)],
    dataset_version: str = Query(...),
    completed_from: datetime | None = Query(default=None),
    completed_to: datetime | None = Query(default=None),
    task_families: list[str] = Query(default=[]),
    status: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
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
        page = await training_data_candidate_repository.list_for_workspace(
            db,
            workspace_id=workspace_id,
            user_id=user_id,
            completed_from=completed_from,
            completed_to=completed_to,
            task_families=tuple(task_families),
            status=status,
            cursor=_decode_cursor(cursor),
            limit=limit,
        )
    if page is None:
        raise RequestInvalidException("workspace not found", data={"code": "workspace_not_found"})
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
            processing_count=page.processing_count,
            next_cursor=_encode_cursor(page.next_cursor),
        )
    )
