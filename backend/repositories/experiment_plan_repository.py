"""PostgreSQL repository for experiment plan."""

from __future__ import annotations

from datetime import datetime, timezone

from domain.goal import (
    ExperimentPlanRecord,
)
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
from infra.persistence.postgres.models.objective import (
    ObjectiveExperimentPlanORM,
    ObjectiveExperimentSelectionORM,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


class ExperimentPlanRepository:
    backend_name = "postgresql"

    async def upsert_plan(self, plan: ExperimentPlanRecord) -> ExperimentPlanRecord:
        if plan.parent_plan_id is not None:
            raise ValueError("use append_plan_revision for a successor revision")
        async with AsyncSessionLocal() as db, db.begin():
            await _validate_source_message(db, plan)
            await _validate_selection_basis(db, plan)
            row = await db.get(ObjectiveExperimentPlanORM, plan.plan_id)
            if row is not None:
                existing = ExperimentPlanRecord(
                    plan_id=row.plan_id,
                    workspace_id=row.workspace_id,
                    objective_id=row.objective_id,
                    title=row.title,
                    content=row.content,
                    status=row.status,
                    source_message_id=row.source_message_id,
                    source_links=tuple(row.source_links),
                    metadata=row.metadata_json,
                    plan_version=row.plan_version,
                    parent_plan_id=row.parent_plan_id,
                    structured_plan=row.structured_plan,
                    created_by=row.created_by,
                    updated_by=row.updated_by,
                    created_at=_isoformat(row.created_at),
                    updated_at=_isoformat(row.updated_at),
                )
                if existing == plan:
                    return existing
                raise ResourceConflictException(
                    "experiment plan revisions are immutable",
                    data={
                        "code": "experiment_plan_revision_immutable",
                        "plan_id": plan.plan_id,
                        "plan_version": plan.plan_version,
                    },
                )
            row = ObjectiveExperimentPlanORM(
                plan_id=plan.plan_id,
                workspace_id=plan.workspace_id,
                objective_id=plan.objective_id,
                title=plan.title,
                content=plan.content,
                status=plan.status,
                source_message_id=plan.source_message_id,
                source_links=list(plan.source_links),
                metadata_json=plan.metadata,
                plan_version=plan.plan_version,
                parent_plan_id=plan.parent_plan_id,
                structured_plan=plan.structured_plan,
                created_by=plan.created_by,
                updated_by=plan.updated_by,
                created_at=_datetime(plan.created_at),
                updated_at=_datetime(plan.updated_at),
            )
            db.add(row)
            await db.flush()
            return ExperimentPlanRecord(
                plan_id=row.plan_id,
                workspace_id=row.workspace_id,
                objective_id=row.objective_id,
                title=row.title,
                content=row.content,
                status=row.status,
                source_message_id=row.source_message_id,
                source_links=tuple(row.source_links),
                metadata=row.metadata_json,
                plan_version=row.plan_version,
                parent_plan_id=row.parent_plan_id,
                structured_plan=row.structured_plan,
                created_by=row.created_by,
                updated_by=row.updated_by,
                created_at=_isoformat(row.created_at),
                updated_at=_isoformat(row.updated_at),
            )

    async def append_plan_revision(
        self, plan: ExperimentPlanRecord
    ) -> ExperimentPlanRecord:
        parent_plan_id = plan.parent_plan_id
        if parent_plan_id is None:
            raise ValueError("successor revision requires parent_plan_id")
        async with AsyncSessionLocal() as db, db.begin():
            parent_row = await db.scalar(
                select(ObjectiveExperimentPlanORM)
                .where(ObjectiveExperimentPlanORM.plan_id == parent_plan_id)
                .with_for_update()
            )
            if parent_row is None:
                raise ValueError("experiment plan parent revision was not found")
            _validate_successor(parent_row, plan)
            if await db.get(ObjectiveExperimentPlanORM, plan.plan_id) is not None:
                raise ResourceConflictException(
                    "experiment plan revision identity already exists",
                    data={
                        "code": "experiment_plan_revision_identity_conflict",
                        "plan_id": plan.plan_id,
                        "plan_version": plan.plan_version,
                        "parent_plan_id": parent_plan_id,
                    },
                )
            existing_child = await db.scalar(
                select(ObjectiveExperimentPlanORM.plan_id).where(
                    ObjectiveExperimentPlanORM.parent_plan_id == parent_row.plan_id
                )
            )
            if existing_child is not None:
                raise ResourceConflictException(
                    "experiment plan revision has already been superseded",
                    data={
                        "code": "experiment_plan_revision_superseded",
                        "plan_id": plan.plan_id,
                        "parent_plan_id": parent_plan_id,
                    },
                )
            await _validate_source_message(db, plan)
            await _validate_selection_basis(db, plan)
            row = ObjectiveExperimentPlanORM(
                plan_id=plan.plan_id,
                workspace_id=plan.workspace_id,
                objective_id=plan.objective_id,
                title=plan.title,
                content=plan.content,
                status=plan.status,
                source_message_id=plan.source_message_id,
                source_links=list(plan.source_links),
                metadata_json=plan.metadata,
                plan_version=plan.plan_version,
                parent_plan_id=plan.parent_plan_id,
                structured_plan=plan.structured_plan,
                created_by=plan.created_by,
                updated_by=plan.updated_by,
                created_at=_datetime(plan.created_at),
                updated_at=_datetime(plan.updated_at),
            )
            db.add(row)
            try:
                await db.flush()
            except IntegrityError as exc:
                if _constraint_name(exc) == (
                    "uq_objective_experiment_plans_parent_plan_id"
                ):
                    raise ResourceConflictException(
                        "experiment plan revision has already been superseded",
                        data={
                            "code": "experiment_plan_revision_superseded",
                            "plan_id": plan.plan_id,
                            "parent_plan_id": parent_plan_id,
                        },
                    ) from exc
                raise
            return ExperimentPlanRecord(
                plan_id=row.plan_id,
                workspace_id=row.workspace_id,
                objective_id=row.objective_id,
                title=row.title,
                content=row.content,
                status=row.status,
                source_message_id=row.source_message_id,
                source_links=tuple(row.source_links),
                metadata=row.metadata_json,
                plan_version=row.plan_version,
                parent_plan_id=row.parent_plan_id,
                structured_plan=row.structured_plan,
                created_by=row.created_by,
                updated_by=row.updated_by,
                created_at=_isoformat(row.created_at),
                updated_at=_isoformat(row.updated_at),
            )

    async def read_plan(
        self,
        workspace_id: str,
        objective_id: str,
        plan_id: str,
    ) -> ExperimentPlanRecord | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(
                select(ObjectiveExperimentPlanORM).where(
                    ObjectiveExperimentPlanORM.plan_id == plan_id,
                    ObjectiveExperimentPlanORM.workspace_id == workspace_id,
                    ObjectiveExperimentPlanORM.objective_id == objective_id,
                )
            )
            if row is None:
                return None
            return ExperimentPlanRecord(
                plan_id=row.plan_id,
                workspace_id=row.workspace_id,
                objective_id=row.objective_id,
                title=row.title,
                content=row.content,
                status=row.status,
                source_message_id=row.source_message_id,
                source_links=tuple(row.source_links),
                metadata=row.metadata_json,
                plan_version=row.plan_version,
                parent_plan_id=row.parent_plan_id,
                structured_plan=row.structured_plan,
                created_by=row.created_by,
                updated_by=row.updated_by,
                created_at=_isoformat(row.created_at),
                updated_at=_isoformat(row.updated_at),
            )

    async def list_plans(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> tuple[ExperimentPlanRecord, ...]:
        async with AsyncSessionLocal() as db:
            rows = await db.scalars(
                select(ObjectiveExperimentPlanORM)
                .where(
                    ObjectiveExperimentPlanORM.workspace_id == workspace_id,
                    ObjectiveExperimentPlanORM.objective_id == objective_id,
                )
                .order_by(
                    ObjectiveExperimentPlanORM.updated_at.desc(),
                    ObjectiveExperimentPlanORM.created_at.desc(),
                    ObjectiveExperimentPlanORM.plan_id,
                )
            )
            records = tuple(
                ExperimentPlanRecord(
                    plan_id=row.plan_id,
                    workspace_id=row.workspace_id,
                    objective_id=row.objective_id,
                    title=row.title,
                    content=row.content,
                    status=row.status,
                    source_message_id=row.source_message_id,
                    source_links=tuple(row.source_links),
                    metadata=row.metadata_json,
                    plan_version=row.plan_version,
                    parent_plan_id=row.parent_plan_id,
                    structured_plan=row.structured_plan,
                    created_by=row.created_by,
                    updated_by=row.updated_by,
                    created_at=_isoformat(row.created_at),
                    updated_at=_isoformat(row.updated_at),
                )
                for row in rows
            )
            superseded_ids = {
                record.parent_plan_id
                for record in records
                if record.parent_plan_id is not None
            }
            return tuple(
                record for record in records if record.plan_id not in superseded_ids
            )


async def _validate_selection_basis(db: AsyncSession, plan: ExperimentPlanRecord) -> None:
    selection_ids = {
        selection_id
        for variable in (plan.structured_plan or {}).get("variables", ())
        for selection_id in variable.get("basis_selection_ids", ())
    }
    if selection_ids:
        stored = await db.scalars(select(ObjectiveExperimentSelectionORM.selection_id).where(
            ObjectiveExperimentSelectionORM.workspace_id == plan.workspace_id,
            ObjectiveExperimentSelectionORM.objective_id == plan.objective_id,
            ObjectiveExperimentSelectionORM.selection_id.in_(selection_ids),
        ))
        if set(stored) != selection_ids:
            raise RequestInvalidException(data={"code": "experiment_plan_selection_invalid"})


async def _validate_source_message(
    db: AsyncSession,
    plan: ExperimentPlanRecord,
) -> None:
    if plan.source_message_id is None:
        return
    message = await db.get(MessageORM, plan.source_message_id)
    chat = (
        await db.get(ConversationORM, message.conversation_id)
        if message is not None
        else None
    )
    if message is None or chat is None or chat.workspace_id != plan.workspace_id:
        raise ValueError("historical source message must belong to the plan workspace")


def _validate_successor(
    parent: ObjectiveExperimentPlanORM,
    successor: ExperimentPlanRecord,
) -> None:
    if (
        successor.parent_plan_id != parent.plan_id
        or successor.workspace_id != parent.workspace_id
        or successor.objective_id != parent.objective_id
        or successor.plan_version != parent.plan_version + 1
        or successor.created_by != parent.created_by
        or successor.created_at != _isoformat(parent.created_at)
    ):
        raise ValueError("experiment plan revision does not continue its parent")


def _constraint_name(exc: IntegrityError) -> str | None:
    diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
    value = getattr(diagnostic, "constraint_name", None)
    return str(value) if value else None


def _datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


__all__ = ["ExperimentPlanRepository"]


ExperimentPlanRepo = ExperimentPlanRepository()
