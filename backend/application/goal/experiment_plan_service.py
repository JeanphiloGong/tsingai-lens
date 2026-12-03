"""Persistence operations for researcher-authored experiment plans."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha1
from typing import Any, Mapping

from application.source import workspace_service
from domain.goal import ExperimentPlanRecord, ExperimentPlanStatus
from exceptions import RequestInvalidException, ResourceNotFoundException
from repositories.experiment_plan_repository import ExperimentPlanRepo


class ExperimentPlanNotFoundError(ResourceNotFoundException):
    def __init__(self, workspace_id: str, objective_id: str, plan_id: str) -> None:
        super().__init__(
            f"experiment plan not found: {plan_id}",
            data={
                "code": "experiment_plan_not_found",
                "workspace_id": workspace_id,
                "objective_id": objective_id,
                "plan_id": plan_id,
            },
        )


async def create_plan(
    *,
    workspace_id: str,
    objective_id: str,
    title: str,
    content: str,
    structured_plan: Mapping[str, Any] | None = None,
    created_by: str,
) -> ExperimentPlanRecord:
    await workspace_service.get_workspace_for_user(workspace_id, created_by)
    now = _now_iso()
    return await ExperimentPlanRepo.upsert_plan(
        ExperimentPlanRecord(
            plan_id=_plan_id(workspace_id, objective_id, title, content, now),
            workspace_id=workspace_id,
            objective_id=objective_id,
            title=title,
            content=content,
            status="draft",
            source_message_id=None,
            source_links=(),
            metadata={"source": "manual"},
            created_by=created_by,
            updated_by=created_by,
            structured_plan=deepcopy(structured_plan),
            created_at=now,
            updated_at=now,
        )
    )


async def list_plans(
    workspace_id: str,
    objective_id: str,
    *,
    user_id: str,
) -> tuple[ExperimentPlanRecord, ...]:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    return await ExperimentPlanRepo.list_plans(workspace_id, objective_id)


async def read_plan(
    workspace_id: str,
    objective_id: str,
    plan_id: str,
    *,
    user_id: str,
) -> ExperimentPlanRecord:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    plan = await ExperimentPlanRepo.read_plan(workspace_id, objective_id, plan_id)
    if plan is None:
        raise ExperimentPlanNotFoundError(workspace_id, objective_id, plan_id)
    return plan


async def update_plan(
    *,
    workspace_id: str,
    objective_id: str,
    plan_id: str,
    title: str | None = None,
    content: str | None = None,
    status: ExperimentPlanStatus | None = None,
    structured_plan: Mapping[str, Any] | None = None,
    updated_by: str,
) -> ExperimentPlanRecord:
    await workspace_service.get_workspace_for_user(workspace_id, updated_by)
    if not updated_by.strip():
        raise RequestInvalidException(data={"code": "experiment_plan_invalid"})
    plan = await ExperimentPlanRepo.read_plan(workspace_id, objective_id, plan_id)
    if plan is None:
        raise ExperimentPlanNotFoundError(workspace_id, objective_id, plan_id)
    now = _now_iso()
    return await ExperimentPlanRepo.append_plan_revision(
        plan.next_revision(
            plan_id=_plan_id(plan.plan_id, plan.plan_version + 1, title, content, status, now),
            title=plan.title if title is None else title,
            content=plan.content if content is None else content,
            status=plan.status if status is None else status,
            structured_plan=(
                plan.structured_plan if structured_plan is None else deepcopy(structured_plan)
            ),
            updated_by=updated_by,
            updated_at=now,
            source_links=plan.source_links,
            metadata=plan.metadata,
        )
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plan_id(*parts: object) -> str:
    payload = "\x1f".join(str(part or "") for part in parts)
    return "exp_" + sha1(payload.encode("utf-8")).hexdigest()[:16]


__all__ = ["ExperimentPlanNotFoundError", "create_plan", "list_plans", "read_plan", "update_plan"]
