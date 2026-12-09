"""Read projections for Discovery results attached to a Work Item."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select

from exceptions import ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.objective import ObjectiveResearchORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import WorkspaceORM


@dataclass(frozen=True)
class DiscoveryObjectiveResult:
    objective_id: str
    question: str
    source_relationship_ids: tuple[str, ...]
    child_work_item_id: str
    child_stage: str


@dataclass(frozen=True)
class DiscoveryResult:
    work_item_id: str
    revision: int
    status: str
    current_stage: str
    objectives: tuple[DiscoveryObjectiveResult, ...]


class DiscoveryRepository:
    async def read_discovery_results(
        self, *, work_item_id: str, user_id: str
    ) -> DiscoveryResult:
        async with database.AsyncSessionLocal() as db:
            parent = await db.scalar(
                select(WorkItemORM)
                .join(
                    WorkspaceORM,
                    WorkspaceORM.workspace_id == WorkItemORM.workspace_id,
                )
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkItemORM.kind == "workspace_analysis",
                    WorkspaceORM.owner_user_id == user_id,
                )
            )
            if parent is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )

            rows = (
                await db.execute(
                    select(WorkItemORM, ObjectiveResearchORM)
                    .join(
                        ObjectiveResearchORM,
                        (ObjectiveResearchORM.workspace_id == WorkItemORM.workspace_id)
                        & (ObjectiveResearchORM.objective_id == WorkItemORM.objective_id),
                    )
                    .where(
                        WorkItemORM.parent_work_item_id == parent.work_item_id,
                        WorkItemORM.kind == "objective_research",
                    )
                    .order_by(ObjectiveResearchORM.rank, WorkItemORM.work_item_id)
                )
            ).all()
            return DiscoveryResult(
                work_item_id=parent.work_item_id,
                revision=parent.revision,
                status=parent.status,
                current_stage=parent.current_stage,
                objectives=tuple(
                    DiscoveryObjectiveResult(
                        objective_id=child.objective_id,
                        question=str(objective.payload.get("question") or ""),
                        source_relationship_ids=tuple(
                            objective.payload.get("source_relationship_ids") or ()
                        ),
                        child_work_item_id=child.work_item_id,
                        child_stage=child.current_stage,
                    )
                    for child, objective in rows
                ),
            )


__all__ = [
    "DiscoveryObjectiveResult",
    "DiscoveryRepository",
    "DiscoveryResult",
]
