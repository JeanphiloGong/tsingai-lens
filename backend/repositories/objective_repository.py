"""PostgreSQL repository for objective."""

from __future__ import annotations

from contextlib import nullcontext

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import (
    Any,
    Final,
    Mapping,
)

from domain.core.finding import (
    Finding,
    FindingMechanismRelation,
    FindingPaperContribution,
)
from domain.core.research_objective import (
    InspectedObjectiveSourceRef,
    ObjectiveEvidence,
    ObjectiveFactSet,
    PaperContribution,
    PaperStudyDisposition,
    PaperStudyDispositionStatus,
    PreparedDocumentInput,
)
from research.domain.objective import ResearchObjective
from domain.core.research_objective import _scoped_id as objective_scoped_id
from domain.core.scientific_fact import (
    ScientificAttribute,
    ScientificComparison,
    ScientificContext,
    ScientificResult,
    ScientificVariable,
)
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.postgres.models.workspace import (
    DocumentORM,
    WorkspaceORM,
    DocumentPreparationORM,
)
from exceptions import ResourceConflictException, ResourceNotFoundException
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
)
from infra.execution_stats import ExecutionStats, ModelUsage, TokenUsage
from sqlalchemy import func, select, update, or_, exists
from sqlalchemy.ext.asyncio import AsyncSession

OBJECTIVE_ANALYSIS_STATUSES: Final[frozenset[str]] = frozenset(
    {"queued", "running", "succeeded", "failed"}
)

OBJECTIVE_ANALYSIS_ORIGINS: Final[frozenset[str]] = frozenset(
    {"system_generated", "human_authored", "agent_authored", "hybrid"}
)

OBJECTIVE_ANALYSIS_RECORD_SOURCES: Final[frozenset[str]] = frozenset(
    {"experiment_graph", "authored_snapshot", "legacy_snapshot"}
)

OBJECTIVE_ANALYSIS_ABSTENTION_REASONS: Final[frozenset[str]] = frozenset(
    {"no_comparable_evidence", "no_grounded_evidence", "insufficient_evidence"}
)

OBJECTIVE_ANALYSIS_STATUS_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "queued": frozenset({"running", "failed"}),
    "running": frozenset({"succeeded", "failed"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
}


def _datetime_or_none(value: datetime | str | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class ObjectiveAnalysis:
    workspace_id: str
    objective_id: str
    analysis_version: int
    document_inputs: tuple[PreparedDocumentInput, ...]
    pipeline_version: str
    model_name: str | None
    prompt_versions: dict[str, str]
    stats: ExecutionStats = field(default_factory=ExecutionStats)
    status: str = "queued"
    phase: str = "queued"
    processed_document_count: int = 0
    total_document_count: int = 0
    current_document_id: str | None = None
    progress_message: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    diagnostics: tuple[Mapping[str, Any], ...] = ()
    origin: str = "system_generated"
    scientific_record_source: str = "experiment_graph"
    source_analysis_version: int | None = None
    created_by_user_id: str | None = None
    created_by_tool_call_id: str | None = None
    abstention_reason: str | None = None
    abstention_note: str | None = None

    def __post_init__(self) -> None:
        if not self.workspace_id or not self.objective_id:
            raise ValueError("objective analysis requires workspace and objective IDs")
        if self.analysis_version < 1:
            raise ValueError("analysis_version must be a positive integer")
        document_ids = [item.document_id for item in self.document_inputs]
        if not document_ids:
            raise ValueError("objective analysis requires prepared document inputs")
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("objective analysis document inputs must be unique")
        if not self.pipeline_version:
            raise ValueError("objective analysis requires pipeline_version")
        if self.origin == "system_generated":
            if self.scientific_record_source == "authored_snapshot":
                raise ValueError(
                    "system-generated analysis cannot use authored_snapshot"
                )
            if any(
                value is not None
                for value in (
                    self.source_analysis_version,
                    self.created_by_user_id,
                    self.created_by_tool_call_id,
                )
            ):
                raise ValueError(
                    "system-generated analysis cannot have authoring provenance"
                )
        elif self.origin == "agent_authored":
            if self.scientific_record_source not in {
                "authored_snapshot",
                "experiment_graph",
            }:
                raise ValueError(
                    "authored analysis requires authored_snapshot or experiment_graph"
                )
            if not self.created_by_user_id or not self.created_by_tool_call_id:
                raise ValueError(
                    "agent-authored analysis requires user and tool-call provenance"
                )
            if (
                self.source_analysis_version is not None
                and self.source_analysis_version >= self.analysis_version
            ):
                raise ValueError("authored analysis source must be an older version")
        else:
            if self.scientific_record_source not in {
                "authored_snapshot",
                "experiment_graph",
            }:
                raise ValueError(
                    "authored analysis requires authored_snapshot or experiment_graph"
                )
            if self.source_analysis_version is None:
                raise ValueError("authored analysis requires source_analysis_version")
            if self.source_analysis_version >= self.analysis_version:
                raise ValueError("authored analysis source must be an older version")
            if not self.created_by_user_id:
                raise ValueError("authored analysis requires created_by_user_id")
        if self.abstention_reason is not None and not self.abstention_note:
            raise ValueError("analysis abstention requires an explanation")
        if self.abstention_reason is None and self.abstention_note is not None:
            raise ValueError("abstention note requires an abstention reason")
        if self.processed_document_count < 0 or self.total_document_count < 0:
            raise ValueError("analysis document counts cannot be negative")
        if self.processed_document_count > self.total_document_count:
            raise ValueError("processed document count exceeds total")
        if self.total_document_count != len(self.document_inputs):
            raise ValueError("analysis document input count must match total")
        if self.status == "failed" and not self.error_message:
            raise ValueError("failed objective analysis requires error_message")
        if self.status == "succeeded" and self.error_message is not None:
            raise ValueError("succeeded objective analysis cannot have an error")

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.workspace_id, self.objective_id, self.analysis_version)

    def start(self, *, started_at: datetime | None = None) -> "ObjectiveAnalysis":
        return self._transition(
            "running",
            phase="started",
            started_at=started_at or self.started_at,
            error_code=None,
            error_message=None,
        )

    def update_progress(
        self,
        *,
        phase: str,
        processed_document_count: int,
        total_document_count: int,
        current_document_id: str | None = None,
        progress_message: str | None = None,
    ) -> "ObjectiveAnalysis":
        if self.status != "running":
            raise ValueError(
                f"cannot update analysis progress while status is {self.status}"
            )
        if total_document_count != self.total_document_count:
            raise ValueError("analysis progress cannot change total document count")
        if not phase.strip():
            raise ValueError("analysis progress requires phase")
        return replace(
            self,
            phase=phase,
            processed_document_count=processed_document_count,
            total_document_count=total_document_count,
            current_document_id=current_document_id,
            progress_message=progress_message,
        )

    def succeed(
        self,
        *,
        completed_at: datetime | None = None,
        abstention_reason: str | None = None,
        abstention_note: str | None = None,
    ) -> "ObjectiveAnalysis":
        return self._transition(
            "succeeded",
            phase="completed",
            processed_document_count=self.total_document_count,
            current_document_id=None,
            progress_message="Objective analysis completed.",
            error_code=None,
            error_message=None,
            completed_at=completed_at or self.completed_at,
            abstention_reason=abstention_reason,
            abstention_note=abstention_note,
        )

    def fail(
        self,
        *,
        error_code: str,
        error_message: str,
        completed_at: datetime | None = None,
    ) -> "ObjectiveAnalysis":
        if not error_code.strip():
            raise ValueError("analysis failure requires error_code")
        if not error_message.strip():
            raise ValueError("analysis failure requires error_message")
        return self._transition(
            "failed",
            phase="failed",
            current_document_id=None,
            error_code=error_code,
            error_message=error_message,
            completed_at=completed_at or self.completed_at,
        )

    def _transition(self, target: str, **changes: Any) -> "ObjectiveAnalysis":
        if target not in OBJECTIVE_ANALYSIS_STATUS_TRANSITIONS[self.status]:
            raise ValueError(
                f"invalid objective analysis transition: {self.status} -> {target}"
            )
        return replace(self, status=target, **changes)


@dataclass(frozen=True)
class StoredObjective:
    objective: ResearchObjective
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AnalysisLeaseLostError(RuntimeError):
    """A superseded analysis worker cannot change or publish its version."""


@dataclass(frozen=True)
class ObjectiveAnalysisJobSnapshot:
    analysis: ObjectiveAnalysis
    worker_id: str
    lease_version: int


class ObjectiveRepository:
    backend_name = "postgres"

    async def replace(
        self,
        workspace_id: str,
        facts: ObjectiveFactSet,
        *,
        db: AsyncSession | None = None,
    ) -> None:
        for objective in facts.research_objectives:
            if objective.workspace_id != workspace_id:
                raise ValueError("objective belongs to another workspace")
            if objective.origin != "system_discovered":
                raise ValueError("Objective discovery can only replace system candidates")

        now = datetime.now(timezone.utc)
        objective_ids = [item.objective_id for item in facts.research_objectives]
        async with AsyncSessionLocal.begin() if db is None else nullcontext(db) as db:
            workspace = await db.get(WorkspaceORM, workspace_id, with_for_update=True)
            if workspace is None:
                raise FileNotFoundError(f"workspace not found: {workspace_id}")
            workspace.discovery_ready = facts.research_objectives_ready
            workspace.discovery_document_inputs = [
                {
                    "document_id": item.document_id,
                    "preparation_fingerprint": item.preparation_fingerprint,
                }
                for item in facts.document_inputs
            ]
            workspace.discovery_objective_ids = objective_ids
            workspace.discovery_study_dispositions = [
                {
                    "document_id": item.document_id,
                    "study_id": item.study_id,
                    "relationship_id": item.relationship_id,
                    "status": item.status.value,
                    "objective_id": item.objective_id,
                    "reason": item.reason,
                }
                for item in facts.study_dispositions
            ]
            workspace.discovery_updated_at = now

            existing_system_rows = tuple(
                await db.scalars(
                    select(ObjectiveResearchORM).where(
                        ObjectiveResearchORM.workspace_id == workspace_id,
                        ObjectiveResearchORM.origin == "system_discovered",
                    )
                )
            )
            retained_ids = set(objective_ids)
            for row in existing_system_rows:
                if (
                    row.payload.get("confirmation_status", "candidate") == "candidate"
                    and row.objective_id not in retained_ids
                ):
                    await db.delete(row)

            for objective in facts.research_objectives:
                row = await db.get(
                    ObjectiveResearchORM,
                    (workspace_id, objective.objective_id),
                )
                if row is not None:
                    if row.origin != "system_discovered":
                        raise ValueError("research objective identity collision")
                    objective = replace(
                        objective,
                        confirmation_status=row.payload.get(
                            "confirmation_status", "candidate"
                        ),
                        active_analysis_version=row.payload.get("active_analysis_version"),
                        published_analysis_version=row.payload.get(
                            "published_analysis_version"
                        ),
                    )
                    row.rank = objective.rank or row.rank
                    row.origin = objective.origin
                    row.created_by_tool_call_id = objective.created_by_tool_call_id
                    row.payload = asdict(objective)
                    row.updated_at = now
                    continue
                db.add(
                    ObjectiveResearchORM(
                        workspace_id=objective.workspace_id,
                        objective_id=objective.objective_id,
                        rank=objective.rank or 1,
                        origin=objective.origin,
                        created_by_tool_call_id=objective.created_by_tool_call_id,
                        payload=asdict(objective),
                        created_at=now,
                        updated_at=now,
                    )
                )


    async def read(self, workspace_id: str) -> ObjectiveFactSet:
        async with AsyncSessionLocal() as db:
            workspace = await db.get(WorkspaceORM, workspace_id)
            if workspace is None:
                return ObjectiveFactSet()
            rows = tuple(
                await db.scalars(
                    select(ObjectiveResearchORM).where(
                        ObjectiveResearchORM.workspace_id == workspace_id,
                        ObjectiveResearchORM.objective_id.in_(
                            workspace.discovery_objective_ids or [""]
                        ),
                    )
                )
            )
            by_id = {
                row.objective_id: ResearchObjective(
                    workspace_id=row.workspace_id,
                    objective_id=row.objective_id,
                    question=row.payload["question"],
                    material_scope=tuple(row.payload.get("material_scope", ())),
                    variables=tuple(row.payload.get("variables", ())),
                    outcomes=tuple(row.payload.get("outcomes", ())),
                    mechanisms=tuple(row.payload.get("mechanisms", ())),
                    constraints=tuple(row.payload.get("constraints", ())),
                    requested_comparator=row.payload.get("requested_comparator"),
                    seed_document_ids=tuple(row.payload.get("seed_document_ids", ())),
                    excluded_document_ids=tuple(
                        row.payload.get("excluded_document_ids", ())
                    ),
                    confidence=row.payload.get("confidence", 0.0),
                    reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                    source_relationship_ids=tuple(
                        row.payload.get("source_relationship_ids", ())
                    ),
                    parent_objective_id=row.payload.get("parent_objective_id"),
                    parent_analysis_version=row.payload.get("parent_analysis_version"),
                    derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                    rank=row.payload.get("rank"),
                    confirmation_status=row.payload["confirmation_status"],
                    active_analysis_version=row.payload.get("active_analysis_version"),
                    published_analysis_version=row.payload.get(
                        "published_analysis_version"
                    ),
                    origin=row.payload["origin"],
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                )
                for row in rows
            }
            return ObjectiveFactSet(
                research_objectives_ready=workspace.discovery_ready,
                document_inputs=tuple(
                    PreparedDocumentInput(
                        document_id=item["document_id"],
                        preparation_fingerprint=item["preparation_fingerprint"],
                    )
                    for item in workspace.discovery_document_inputs
                ),
                research_objectives=tuple(
                    by_id[objective_id]
                    for objective_id in workspace.discovery_objective_ids
                    if objective_id in by_id
                ),
                study_dispositions=tuple(
                    PaperStudyDisposition(
                        document_id=item["document_id"],
                        study_id=item["study_id"],
                        relationship_id=item["relationship_id"],
                        status=PaperStudyDispositionStatus(item["status"]),
                        objective_id=item.get("objective_id"),
                        reason=item.get("reason"),
                    )
                    for item in workspace.discovery_study_dispositions
                ),
            )

    async def list_objectives(
        self,
        workspace_id: str,
    ) -> tuple[ResearchObjective, ...]:
        async with AsyncSessionLocal() as db:
            rows = tuple(
                await db.scalars(
                    select(ObjectiveResearchORM)
                    .where(ObjectiveResearchORM.workspace_id == workspace_id)
                    .order_by(
                        ObjectiveResearchORM.rank,
                        ObjectiveResearchORM.created_at,
                        ObjectiveResearchORM.objective_id,
                    )
                )
            )
            return tuple(
                ResearchObjective(
                    workspace_id=row.workspace_id,
                    objective_id=row.objective_id,
                    question=row.payload["question"],
                    material_scope=tuple(row.payload.get("material_scope", ())),
                    variables=tuple(row.payload.get("variables", ())),
                    outcomes=tuple(row.payload.get("outcomes", ())),
                    mechanisms=tuple(row.payload.get("mechanisms", ())),
                    constraints=tuple(row.payload.get("constraints", ())),
                    requested_comparator=row.payload.get("requested_comparator"),
                    seed_document_ids=tuple(row.payload.get("seed_document_ids", ())),
                    excluded_document_ids=tuple(
                        row.payload.get("excluded_document_ids", ())
                    ),
                    confidence=row.payload.get("confidence", 0.0),
                    reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                    source_relationship_ids=tuple(
                        row.payload.get("source_relationship_ids", ())
                    ),
                    parent_objective_id=row.payload.get("parent_objective_id"),
                    parent_analysis_version=row.payload.get("parent_analysis_version"),
                    derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                    rank=row.payload.get("rank"),
                    confirmation_status=row.payload["confirmation_status"],
                    active_analysis_version=row.payload.get("active_analysis_version"),
                    published_analysis_version=row.payload.get(
                        "published_analysis_version"
                    ),
                    origin=row.payload["origin"],
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                )
                for row in rows
            )

    async def list_objective_records(
        self,
        workspace_id: str,
    ) -> tuple[StoredObjective, ...]:
        async with AsyncSessionLocal() as db:
            rows = tuple(
                await db.scalars(
                    select(ObjectiveResearchORM)
                    .where(ObjectiveResearchORM.workspace_id == workspace_id)
                    .order_by(
                        ObjectiveResearchORM.rank,
                        ObjectiveResearchORM.created_at,
                        ObjectiveResearchORM.objective_id,
                    )
                )
            )
            return tuple(
                StoredObjective(
                    objective=ResearchObjective(
                        workspace_id=row.workspace_id,
                        objective_id=row.objective_id,
                        question=row.payload["question"],
                        material_scope=tuple(row.payload.get("material_scope", ())),
                        variables=tuple(row.payload.get("variables", ())),
                        outcomes=tuple(row.payload.get("outcomes", ())),
                        mechanisms=tuple(row.payload.get("mechanisms", ())),
                        constraints=tuple(row.payload.get("constraints", ())),
                        requested_comparator=row.payload.get("requested_comparator"),
                        seed_document_ids=tuple(
                            row.payload.get("seed_document_ids", ())
                        ),
                        excluded_document_ids=tuple(
                            row.payload.get("excluded_document_ids", ())
                        ),
                        confidence=row.payload.get("confidence", 0.0),
                        reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                        source_relationship_ids=tuple(
                            row.payload.get("source_relationship_ids", ())
                        ),
                        parent_objective_id=row.payload.get("parent_objective_id"),
                        parent_analysis_version=row.payload.get(
                            "parent_analysis_version"
                        ),
                        derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                        rank=row.payload.get("rank"),
                        confirmation_status=row.payload["confirmation_status"],
                        active_analysis_version=row.payload.get(
                            "active_analysis_version"
                        ),
                        published_analysis_version=row.payload.get(
                            "published_analysis_version"
                        ),
                        origin=row.payload["origin"],
                        created_by_user_id=row.payload.get("created_by_user_id"),
                        created_by_tool_call_id=row.payload.get(
                            "created_by_tool_call_id"
                        ),
                    ),
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                for row in rows
            )

    async def create_authored_candidate(
        self,
        objective: ResearchObjective,
        *,
        created_by_user_id: str,
        created_by_tool_call_id: str,
    ) -> ResearchObjective:
        if objective.origin != "chat_assisted":
            raise ValueError("authored candidate must have chat_assisted origin")
        if objective.created_by_user_id != created_by_user_id or (
            objective.created_by_tool_call_id != created_by_tool_call_id
        ):
            raise ValueError("authored candidate provenance does not match the request")
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db, db.begin():
            prior = await db.scalar(
                select(ObjectiveResearchORM).where(
                    ObjectiveResearchORM.created_by_tool_call_id
                    == created_by_tool_call_id
                )
            )
            if prior is not None:
                existing = ResearchObjective(
                    workspace_id=prior.workspace_id,
                    objective_id=prior.objective_id,
                    question=prior.payload["question"],
                    material_scope=tuple(prior.payload.get("material_scope", ())),
                    variables=tuple(prior.payload.get("variables", ())),
                    outcomes=tuple(prior.payload.get("outcomes", ())),
                    mechanisms=tuple(prior.payload.get("mechanisms", ())),
                    constraints=tuple(prior.payload.get("constraints", ())),
                    requested_comparator=prior.payload.get("requested_comparator"),
                    seed_document_ids=tuple(prior.payload.get("seed_document_ids", ())),
                    excluded_document_ids=tuple(
                        prior.payload.get("excluded_document_ids", ())
                    ),
                    confidence=prior.payload.get("confidence", 0.0),
                    reason=prior.payload.get("reason"),
                        reading_sources=tuple(prior.payload.get("reading_sources", ())),
                    source_relationship_ids=tuple(
                        prior.payload.get("source_relationship_ids", ())
                    ),
                    parent_objective_id=prior.payload.get("parent_objective_id"),
                    parent_analysis_version=prior.payload.get(
                        "parent_analysis_version"
                    ),
                    derivation_basis=tuple(prior.payload.get("derivation_basis", ())),
                    rank=prior.payload.get("rank"),
                    confirmation_status=prior.payload["confirmation_status"],
                    active_analysis_version=prior.payload.get(
                        "active_analysis_version"
                    ),
                    published_analysis_version=prior.payload.get(
                        "published_analysis_version"
                    ),
                    origin=prior.payload["origin"],
                    created_by_user_id=prior.payload.get("created_by_user_id"),
                    created_by_tool_call_id=prior.payload.get(
                        "created_by_tool_call_id"
                    ),
                )
                if (
                    existing.workspace_id != objective.workspace_id
                    or existing.objective_id != objective.objective_id
                    or existing.created_by_user_id != created_by_user_id
                    or replace(existing, rank=None) != replace(objective, rank=None)
                ):
                    raise ResourceConflictException(
                        "authored candidate tool call already created a different objective",
                        data={"code": "objective_candidate_identity_conflict", "tool_call_id": created_by_tool_call_id},
                    )
                return existing
            collision = await db.get(
                ObjectiveResearchORM,
                (objective.workspace_id, objective.objective_id),
            )
            if collision is not None:
                raise ResourceConflictException(
                    "research objective identity collision",
                    data={"code": "objective_candidate_identity_conflict", "objective_id": objective.objective_id},
                )
            maximum_rank = await db.scalar(
                select(func.max(ObjectiveResearchORM.rank)).where(
                    ObjectiveResearchORM.workspace_id == objective.workspace_id
                )
            )
            created = replace(
                objective,
                rank=int(maximum_rank or 0) + 1,
            )
            db.add(
                ObjectiveResearchORM(
                    workspace_id=created.workspace_id,
                    objective_id=created.objective_id,
                    rank=created.rank or 1,
                    origin=created.origin,
                    created_by_tool_call_id=created.created_by_tool_call_id,
                    payload=asdict(created),
                    created_at=now,
                    updated_at=now,
                )
            )
            return created

    async def read_objective(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> ResearchObjective | None:
        async with AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveResearchORM,
                (workspace_id, objective_id),
            )
            return (
                ResearchObjective(
                    workspace_id=row.workspace_id,
                    objective_id=row.objective_id,
                    question=row.payload["question"],
                    material_scope=tuple(row.payload.get("material_scope", ())),
                    variables=tuple(row.payload.get("variables", ())),
                    outcomes=tuple(row.payload.get("outcomes", ())),
                    mechanisms=tuple(row.payload.get("mechanisms", ())),
                    constraints=tuple(row.payload.get("constraints", ())),
                    requested_comparator=row.payload.get("requested_comparator"),
                    seed_document_ids=tuple(row.payload.get("seed_document_ids", ())),
                    excluded_document_ids=tuple(
                        row.payload.get("excluded_document_ids", ())
                    ),
                    confidence=row.payload.get("confidence", 0.0),
                    reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                    source_relationship_ids=tuple(
                        row.payload.get("source_relationship_ids", ())
                    ),
                    parent_objective_id=row.payload.get("parent_objective_id"),
                    parent_analysis_version=row.payload.get("parent_analysis_version"),
                    derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                    rank=row.payload.get("rank"),
                    confirmation_status=row.payload["confirmation_status"],
                    active_analysis_version=row.payload.get("active_analysis_version"),
                    published_analysis_version=row.payload.get(
                        "published_analysis_version"
                    ),
                    origin=row.payload["origin"],
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                )
                if row is not None
                else None
            )

    async def read_objective_record(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> StoredObjective | None:
        async with AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveResearchORM,
                (workspace_id, objective_id),
            )
            return (
                StoredObjective(
                    objective=ResearchObjective(
                        workspace_id=row.workspace_id,
                        objective_id=row.objective_id,
                        question=row.payload["question"],
                        material_scope=tuple(row.payload.get("material_scope", ())),
                        variables=tuple(row.payload.get("variables", ())),
                        outcomes=tuple(row.payload.get("outcomes", ())),
                        mechanisms=tuple(row.payload.get("mechanisms", ())),
                        constraints=tuple(row.payload.get("constraints", ())),
                        requested_comparator=row.payload.get("requested_comparator"),
                        seed_document_ids=tuple(
                            row.payload.get("seed_document_ids", ())
                        ),
                        excluded_document_ids=tuple(
                            row.payload.get("excluded_document_ids", ())
                        ),
                        confidence=row.payload.get("confidence", 0.0),
                        reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                        source_relationship_ids=tuple(
                            row.payload.get("source_relationship_ids", ())
                        ),
                        parent_objective_id=row.payload.get("parent_objective_id"),
                        parent_analysis_version=row.payload.get(
                            "parent_analysis_version"
                        ),
                        derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                        rank=row.payload.get("rank"),
                        confirmation_status=row.payload["confirmation_status"],
                        active_analysis_version=row.payload.get(
                            "active_analysis_version"
                        ),
                        published_analysis_version=row.payload.get(
                            "published_analysis_version"
                        ),
                        origin=row.payload["origin"],
                        created_by_user_id=row.payload.get("created_by_user_id"),
                        created_by_tool_call_id=row.payload.get(
                            "created_by_tool_call_id"
                        ),
                    ),
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                if row is not None
                else None
            )

    async def confirm_objective(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> ResearchObjective:
        async with AsyncSessionLocal() as db, db.begin():
            row = await self._locked_objective(db, workspace_id, objective_id)
            objective = ResearchObjective(
                workspace_id=row.workspace_id,
                objective_id=row.objective_id,
                question=row.payload["question"],
                material_scope=tuple(row.payload.get("material_scope", ())),
                variables=tuple(row.payload.get("variables", ())),
                outcomes=tuple(row.payload.get("outcomes", ())),
                mechanisms=tuple(row.payload.get("mechanisms", ())),
                constraints=tuple(row.payload.get("constraints", ())),
                requested_comparator=row.payload.get("requested_comparator"),
                seed_document_ids=tuple(row.payload.get("seed_document_ids", ())),
                excluded_document_ids=tuple(
                    row.payload.get("excluded_document_ids", ())
                ),
                confidence=row.payload.get("confidence", 0.0),
                reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                source_relationship_ids=tuple(
                    row.payload.get("source_relationship_ids", ())
                ),
                parent_objective_id=row.payload.get("parent_objective_id"),
                parent_analysis_version=row.payload.get("parent_analysis_version"),
                derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                rank=row.payload.get("rank"),
                confirmation_status=row.payload["confirmation_status"],
                active_analysis_version=row.payload.get("active_analysis_version"),
                published_analysis_version=row.payload.get(
                    "published_analysis_version"
                ),
                origin=row.payload["origin"],
                created_by_user_id=row.payload.get("created_by_user_id"),
                created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
            )
            if objective.confirmation_status == "confirmed":
                return objective
            confirmed = objective.confirm()
            row.rank = confirmed.rank or row.rank
            row.origin = confirmed.origin
            row.created_by_tool_call_id = confirmed.created_by_tool_call_id
            row.payload = asdict(confirmed)
            row.updated_at = datetime.now(timezone.utc)
            return confirmed

    async def queue_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        *,
        document_inputs: tuple[PreparedDocumentInput, ...],
        pipeline_version: str,
        model_name: str | None,
        prompt_versions: dict[str, str],
        origin: str = "system_generated",
        created_by_user_id: str | None = None,
        created_by_tool_call_id: str | None = None,
        source_analysis_version: int | None = None,
        db: AsyncSession | None = None,
    ) -> tuple[ResearchObjective, ObjectiveAnalysis]:
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal.begin() if db is None else nullcontext(db) as db:
            row = await self._locked_objective(db, workspace_id, objective_id)
            objective = ResearchObjective(
                workspace_id=row.workspace_id,
                objective_id=row.objective_id,
                question=row.payload["question"],
                material_scope=tuple(row.payload.get("material_scope", ())),
                variables=tuple(row.payload.get("variables", ())),
                outcomes=tuple(row.payload.get("outcomes", ())),
                mechanisms=tuple(row.payload.get("mechanisms", ())),
                constraints=tuple(row.payload.get("constraints", ())),
                requested_comparator=row.payload.get("requested_comparator"),
                seed_document_ids=tuple(row.payload.get("seed_document_ids", ())),
                excluded_document_ids=tuple(row.payload.get("excluded_document_ids", ())),
                confidence=row.payload.get("confidence", 0.0),
                reason=row.payload.get("reason"),
                        reading_sources=tuple(row.payload.get("reading_sources", ())),
                source_relationship_ids=tuple(
                    row.payload.get("source_relationship_ids", ())
                ),
                parent_objective_id=row.payload.get("parent_objective_id"),
                parent_analysis_version=row.payload.get("parent_analysis_version"),
                derivation_basis=tuple(row.payload.get("derivation_basis", ())),
                rank=row.payload.get("rank"),
                confirmation_status=row.payload["confirmation_status"],
                active_analysis_version=row.payload.get("active_analysis_version"),
                published_analysis_version=row.payload.get("published_analysis_version"),
                origin=row.payload["origin"],
                created_by_user_id=row.payload.get("created_by_user_id"),
                created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
            )
            if (
                source_analysis_version is not None
                and objective.published_analysis_version != source_analysis_version
            ):
                raise ValueError("source analysis version is stale")
            if objective.confirmation_status == "candidate":
                objective = objective.confirm()
            active_row = await db.scalar(
                select(ObjectiveAnalysisORM)
                .where(
                    ObjectiveAnalysisORM.workspace_id == workspace_id,
                    ObjectiveAnalysisORM.objective_id == objective_id,
                    ObjectiveAnalysisORM.status.in_(("queued", "running")),
                )
                .order_by(ObjectiveAnalysisORM.analysis_version.desc())
                .with_for_update()
            )
            if active_row is not None:
                active = ObjectiveAnalysis(
                    workspace_id=active_row.payload["workspace_id"],
                    objective_id=active_row.payload["objective_id"],
                    analysis_version=active_row.payload["analysis_version"],
                    document_inputs=tuple(
                        (
                            PreparedDocumentInput(
                                document_id=item["document_id"],
                                preparation_fingerprint=item["preparation_fingerprint"],
                            )
                            for item in active_row.payload.get("document_inputs", ())
                        )
                    ),
                    pipeline_version=active_row.payload["pipeline_version"],
                    model_name=active_row.payload.get("model_name"),
                    prompt_versions=active_row.payload.get("prompt_versions", {}),
                    stats=ExecutionStats(
                        duration_ms=(active_row.payload.get("stats") or {}).get(
                            "duration_ms"
                        ),
                        model_usage=tuple(
                            ModelUsage(
                                model_name=item["model_name"],
                                request_count=item["request_count"],
                                token_usage=(
                                    TokenUsage(
                                        input_tokens=item["token_usage"]["input_tokens"],
                                        output_tokens=item["token_usage"]["output_tokens"],
                                        total_tokens=item["token_usage"]["total_tokens"],
                                    )
                                    if item.get("token_usage") is not None
                                    else None
                                ),
                                unreported_request_count=item.get(
                                    "unreported_request_count", 0
                                ),
                            )
                            for item in (active_row.payload.get("stats") or {}).get(
                                "model_usage", ()
                            )
                        ),
                        prompt_versions=(active_row.payload.get("stats") or {}).get(
                            "prompt_versions", {}
                        ),
                    ),
                    status=active_row.payload["status"],
                    phase=active_row.payload["phase"],
                    processed_document_count=active_row.payload["processed_document_count"],
                    total_document_count=active_row.payload["total_document_count"],
                    current_document_id=active_row.payload.get("current_document_id"),
                    progress_message=active_row.payload.get("progress_message"),
                    error_code=active_row.payload.get("error_code"),
                    error_message=active_row.payload.get("error_message"),
                    created_at=_datetime_or_none(active_row.payload.get("created_at")),
                    started_at=_datetime_or_none(active_row.payload.get("started_at")),
                    completed_at=_datetime_or_none(active_row.payload.get("completed_at")),
                    diagnostics=tuple(active_row.payload.get("diagnostics", ())),
                    origin=active_row.payload.get("origin", "system_generated"),
                    scientific_record_source=active_row.payload.get(
                        "scientific_record_source",
                        (
                            "experiment_graph"
                            if active_row.payload.get("origin", "system_generated")
                            == "system_generated"
                            else "authored_snapshot"
                        ),
                    ),
                    source_analysis_version=active_row.payload.get(
                        "source_analysis_version"
                    ),
                    created_by_user_id=active_row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=active_row.payload.get(
                        "created_by_tool_call_id"
                    ),
                    abstention_reason=active_row.payload.get("abstention_reason"),
                    abstention_note=active_row.payload.get("abstention_note"),
                )
                if active.document_inputs != document_inputs:
                    raise ValueError(
                        "an active analysis already uses a different document scope"
                    )
                if (
                    active.origin != origin
                    or active.source_analysis_version != source_analysis_version
                    or active.created_by_user_id != created_by_user_id
                    or active.created_by_tool_call_id != created_by_tool_call_id
                ):
                    raise ValueError(
                        "an active analysis already uses different authoring provenance"
                    )
                row.rank = objective.rank or row.rank
                row.origin = objective.origin
                row.created_by_tool_call_id = objective.created_by_tool_call_id
                row.payload = asdict(objective)
                row.updated_at = now
                return objective, active
            maximum_version = await db.scalar(
                select(func.max(ObjectiveAnalysisORM.analysis_version)).where(
                    ObjectiveAnalysisORM.workspace_id == workspace_id,
                    ObjectiveAnalysisORM.objective_id == objective_id,
                )
            )
            version = int(maximum_version or 0) + 1
            analysis = ObjectiveAnalysis(
                workspace_id=workspace_id,
                objective_id=objective_id,
                analysis_version=version,
                document_inputs=document_inputs,
                pipeline_version=pipeline_version,
                model_name=model_name,
                prompt_versions=dict(prompt_versions),
                total_document_count=len(document_inputs),
                progress_message="Objective analysis is queued.",
                created_at=now,
                origin=origin,
                scientific_record_source=(
                    "experiment_graph"
                    if origin == "system_generated"
                    else "authored_snapshot"
                ),
                created_by_user_id=created_by_user_id,
                created_by_tool_call_id=created_by_tool_call_id,
                source_analysis_version=source_analysis_version,
            )
            objective = objective.queue_analysis(version)
            row.rank = objective.rank or row.rank
            row.origin = objective.origin
            row.created_by_tool_call_id = objective.created_by_tool_call_id
            row.payload = asdict(objective)
            row.updated_at = now
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            db.add(
                ObjectiveAnalysisORM(
                    workspace_id=analysis.workspace_id,
                    objective_id=analysis.objective_id,
                    analysis_version=analysis.analysis_version,
                    status=analysis.status,
                    payload=next_analysis_payload,
                    created_at=analysis.created_at or now,
                    updated_at=now,
                )
            )
            return objective, analysis

    async def start_authored_analysis(
        self,
        db: AsyncSession,
        analysis: ObjectiveAnalysis,
        *,
        user_id: str,
        execution_id: str,
    ) -> ObjectiveAnalysisJobSnapshot:
        objective = await self._locked_objective(
            db, analysis.workspace_id, analysis.objective_id
        )
        row = await self._locked_analysis(db, *analysis.key)
        if (
            row.status != "queued"
            or analysis.origin != "human_authored"
            or row.payload.get("created_by_user_id") != user_id
            or objective.payload.get("active_analysis_version") != analysis.analysis_version
        ):
            raise ResourceConflictException(
                "Finding analysis snapshot could not be started.",
                data={
                    "code": "analysis_claim_conflict",
                    "analysis_version": analysis.analysis_version,
                },
            )
        now = datetime.now(timezone.utc)
        running = analysis.start(started_at=now)
        row.status = running.status
        row.payload = {
            **row.payload,
            "status": running.status,
            "phase": running.phase,
            "started_at": now.isoformat(),
        }
        row.worker_id = execution_id
        row.lease_version += 1
        row.heartbeat_at = now
        row.lease_expires_at = now + timedelta(minutes=5)
        row.updated_at = now
        return ObjectiveAnalysisJobSnapshot(running, execution_id, row.lease_version)

    async def claim_next_objective_analysis_job(
        self, *, worker_id: str, lease_duration: timedelta
    ) -> ObjectiveAnalysisJobSnapshot | None:
        now = datetime.now(timezone.utc)
        claimable = or_(
            ObjectiveAnalysisORM.status == "queued",
            (ObjectiveAnalysisORM.status == "running")
            & (ObjectiveAnalysisORM.lease_expires_at <= now),
        )
        async with AsyncSessionLocal() as db, db.begin():
            # All multi-record analysis transactions lock Objective before Analysis.
            objective = await db.scalar(
                select(ObjectiveResearchORM)
                .where(
                    exists(
                        select(ObjectiveAnalysisORM.analysis_version).where(
                            ObjectiveAnalysisORM.workspace_id
                            == ObjectiveResearchORM.workspace_id,
                            ObjectiveAnalysisORM.objective_id
                            == ObjectiveResearchORM.objective_id,
                            ObjectiveAnalysisORM.analysis_version
                            == ObjectiveResearchORM.payload[
                                "active_analysis_version"
                            ].as_integer(),
                            ObjectiveAnalysisORM.payload["origin"].as_string()
                            == "system_generated",
                            claimable,
                        )
                    )
                )
                .order_by(
                    ObjectiveResearchORM.created_at, ObjectiveResearchORM.objective_id
                )
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if objective is None:
                return None
            row = await db.scalar(
                select(ObjectiveAnalysisORM)
                .where(
                    ObjectiveAnalysisORM.workspace_id == objective.workspace_id,
                    ObjectiveAnalysisORM.objective_id == objective.objective_id,
                    ObjectiveAnalysisORM.analysis_version
                    == objective.payload["active_analysis_version"],
                    claimable,
                )
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            row.worker_id = worker_id
            row.lease_version += 1
            row.lease_expires_at = now + lease_duration
            row.heartbeat_at = now
            analysis = ObjectiveAnalysis(
                workspace_id=row.payload["workspace_id"],
                objective_id=row.payload["objective_id"],
                analysis_version=row.payload["analysis_version"],
                document_inputs=tuple(
                    (
                        PreparedDocumentInput(
                            document_id=item["document_id"],
                            preparation_fingerprint=item["preparation_fingerprint"],
                        )
                        for item in row.payload.get("document_inputs", ())
                    )
                ),
                pipeline_version=row.payload["pipeline_version"],
                model_name=row.payload.get("model_name"),
                prompt_versions=row.payload.get("prompt_versions", {}),
                stats=ExecutionStats(
                    duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                    model_usage=tuple(
                        ModelUsage(
                            model_name=item["model_name"],
                            request_count=item["request_count"],
                            token_usage=(
                                TokenUsage(
                                    input_tokens=item["token_usage"]["input_tokens"],
                                    output_tokens=item["token_usage"]["output_tokens"],
                                    total_tokens=item["token_usage"]["total_tokens"],
                                )
                                if item.get("token_usage") is not None
                                else None
                            ),
                            unreported_request_count=item.get(
                                "unreported_request_count", 0
                            ),
                        )
                        for item in (row.payload.get("stats") or {}).get("model_usage", ())
                    ),
                    prompt_versions=(row.payload.get("stats") or {}).get(
                        "prompt_versions", {}
                    ),
                ),
                status=row.payload["status"],
                phase=row.payload["phase"],
                processed_document_count=row.payload["processed_document_count"],
                total_document_count=row.payload["total_document_count"],
                current_document_id=row.payload.get("current_document_id"),
                progress_message=row.payload.get("progress_message"),
                error_code=row.payload.get("error_code"),
                error_message=row.payload.get("error_message"),
                created_at=_datetime_or_none(row.payload.get("created_at")),
                started_at=_datetime_or_none(row.payload.get("started_at")),
                completed_at=_datetime_or_none(row.payload.get("completed_at")),
                diagnostics=tuple(row.payload.get("diagnostics", ())),
                origin=row.payload.get("origin", "system_generated"),
                scientific_record_source=row.payload.get(
                    "scientific_record_source",
                    (
                        "experiment_graph"
                        if row.payload.get("origin", "system_generated")
                        == "system_generated"
                        else "authored_snapshot"
                    ),
                ),
                source_analysis_version=row.payload.get("source_analysis_version"),
                created_by_user_id=row.payload.get("created_by_user_id"),
                created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                abstention_reason=row.payload.get("abstention_reason"),
                abstention_note=row.payload.get("abstention_note"),
            )
            analysis = (
                analysis.start(started_at=now)
                if analysis.status == "queued"
                else replace(
                    analysis, phase="starting", error_code=None, error_message=None
                )
            )
            row.status = analysis.status
            previous = dict(row.payload or {})
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            for key in ("paper_contributions", "evidence_records", "findings"):
                if key in previous:
                    next_analysis_payload[key] = previous[key]
            row.payload = next_analysis_payload
            row.updated_at = datetime.now(timezone.utc)
            return ObjectiveAnalysisJobSnapshot(
                analysis=analysis, worker_id=worker_id, lease_version=row.lease_version
            )

    async def renew_analysis_lease(
        self, job: ObjectiveAnalysisJobSnapshot, *, lease_duration: timedelta
    ) -> None:
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db, db.begin():
            changed = await db.execute(
                update(ObjectiveAnalysisORM)
                .where(
                    ObjectiveAnalysisORM.workspace_id == job.analysis.workspace_id,
                    ObjectiveAnalysisORM.objective_id == job.analysis.objective_id,
                    ObjectiveAnalysisORM.analysis_version
                    == job.analysis.analysis_version,
                    ObjectiveAnalysisORM.status == "running",
                    ObjectiveAnalysisORM.worker_id == job.worker_id,
                    ObjectiveAnalysisORM.lease_version == job.lease_version,
                    ObjectiveAnalysisORM.lease_expires_at > now,
                )
                .values(heartbeat_at=now, lease_expires_at=now + lease_duration)
            )
            if changed.rowcount != 1:
                raise AnalysisLeaseLostError(f"analysis lease lost: {job.analysis.key}")

    async def lock_analysis_job(
        self, db: AsyncSession, job: ObjectiveAnalysisJobSnapshot
    ) -> None:
        objective = await self._locked_objective(
            db, job.analysis.workspace_id, job.analysis.objective_id
        )
        row = await self._locked_analysis(db, *job.analysis.key)
        now = datetime.now(timezone.utc)
        if (
            row.status != "running"
            or row.worker_id != job.worker_id
            or row.lease_version != job.lease_version
            or row.lease_expires_at is None
            or row.lease_expires_at <= now
            or objective.payload.get("active_analysis_version")
            != job.analysis.analysis_version
        ):
            raise AnalysisLeaseLostError(f"analysis lease lost: {job.analysis.key}")

    async def check_analysis_inputs(
        self, db: AsyncSession, analysis: ObjectiveAnalysis
    ) -> None:
        for item in sorted(analysis.document_inputs, key=lambda item: item.document_id):
            document = await db.get(DocumentORM, item.document_id, with_for_update=True)
            preparation = await db.get(
                DocumentPreparationORM, item.document_id, with_for_update=True
            )
            if (
                document is None
                or document.workspace_id != analysis.workspace_id
                or document.status != "ready"
                or preparation is None
                or not preparation.profile_json
                or preparation.profile_json.get("profile_fingerprint")
                != item.preparation_fingerprint
            ):
                raise ValueError("analysis document input changed")

    async def update_analysis_progress(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        job: ObjectiveAnalysisJobSnapshot,
        phase: str,
        processed_document_count: int,
        total_document_count: int,
        current_document_id: str | None,
        progress_message: str | None,
    ) -> ObjectiveAnalysis:
        async with AsyncSessionLocal() as db, db.begin():
            if (workspace_id, objective_id, analysis_version) != job.analysis.key:
                raise ValueError("analysis mutation belongs to another job")
            await self.lock_analysis_job(db, job)
            row = await self._locked_analysis(db, *job.analysis.key)
            analysis = ObjectiveAnalysis(
                workspace_id=row.payload["workspace_id"],
                objective_id=row.payload["objective_id"],
                analysis_version=row.payload["analysis_version"],
                document_inputs=tuple(
                    (
                        PreparedDocumentInput(
                            document_id=item["document_id"],
                            preparation_fingerprint=item["preparation_fingerprint"],
                        )
                        for item in row.payload.get("document_inputs", ())
                    )
                ),
                pipeline_version=row.payload["pipeline_version"],
                model_name=row.payload.get("model_name"),
                prompt_versions=row.payload.get("prompt_versions", {}),
                stats=ExecutionStats(
                    duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                    model_usage=tuple(
                        ModelUsage(
                            model_name=item["model_name"],
                            request_count=item["request_count"],
                            token_usage=(
                                TokenUsage(
                                    input_tokens=item["token_usage"]["input_tokens"],
                                    output_tokens=item["token_usage"]["output_tokens"],
                                    total_tokens=item["token_usage"]["total_tokens"],
                                )
                                if item.get("token_usage") is not None
                                else None
                            ),
                            unreported_request_count=item.get(
                                "unreported_request_count", 0
                            ),
                        )
                        for item in (row.payload.get("stats") or {}).get("model_usage", ())
                    ),
                    prompt_versions=(row.payload.get("stats") or {}).get(
                        "prompt_versions", {}
                    ),
                ),
                status=row.payload["status"],
                phase=row.payload["phase"],
                processed_document_count=row.payload["processed_document_count"],
                total_document_count=row.payload["total_document_count"],
                current_document_id=row.payload.get("current_document_id"),
                progress_message=row.payload.get("progress_message"),
                error_code=row.payload.get("error_code"),
                error_message=row.payload.get("error_message"),
                created_at=_datetime_or_none(row.payload.get("created_at")),
                started_at=_datetime_or_none(row.payload.get("started_at")),
                completed_at=_datetime_or_none(row.payload.get("completed_at")),
                diagnostics=tuple(row.payload.get("diagnostics", ())),
                origin=row.payload.get("origin", "system_generated"),
                scientific_record_source=row.payload.get(
                    "scientific_record_source",
                    (
                        "experiment_graph"
                        if row.payload.get("origin", "system_generated")
                        == "system_generated"
                        else "authored_snapshot"
                    ),
                ),
                source_analysis_version=row.payload.get("source_analysis_version"),
                created_by_user_id=row.payload.get("created_by_user_id"),
                created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                abstention_reason=row.payload.get("abstention_reason"),
                abstention_note=row.payload.get("abstention_note"),
            ).update_progress(
                phase=phase,
                processed_document_count=processed_document_count,
                total_document_count=total_document_count,
                current_document_id=current_document_id,
                progress_message=progress_message,
            )
            row.status = analysis.status
            previous = dict(row.payload or {})
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            for key in ("paper_contributions", "evidence_records", "findings"):
                if key in previous:
                    next_analysis_payload[key] = previous[key]
            row.payload = next_analysis_payload
            row.updated_at = datetime.now(timezone.utc)
            return analysis

    async def update_analysis_execution_stats(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        job: ObjectiveAnalysisJobSnapshot,
        stats: ExecutionStats,
        model_name: str | None,
        prompt_versions: dict[str, str],
        diagnostics: tuple[dict[str, Any], ...],
    ) -> ObjectiveAnalysis:
        async with AsyncSessionLocal() as db, db.begin():
            if (workspace_id, objective_id, analysis_version) != job.analysis.key:
                raise ValueError("analysis mutation belongs to another job")
            await self.lock_analysis_job(db, job)
            row = await self._locked_analysis(db, *job.analysis.key)
            analysis = replace(
                ObjectiveAnalysis(
                    workspace_id=row.payload["workspace_id"],
                    objective_id=row.payload["objective_id"],
                    analysis_version=row.payload["analysis_version"],
                    document_inputs=tuple(
                        (
                            PreparedDocumentInput(
                                document_id=item["document_id"],
                                preparation_fingerprint=item["preparation_fingerprint"],
                            )
                            for item in row.payload.get("document_inputs", ())
                        )
                    ),
                    pipeline_version=row.payload["pipeline_version"],
                    model_name=row.payload.get("model_name"),
                    prompt_versions=row.payload.get("prompt_versions", {}),
                    stats=ExecutionStats(
                        duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                        model_usage=tuple(
                            ModelUsage(
                                model_name=item["model_name"],
                                request_count=item["request_count"],
                                token_usage=(
                                    TokenUsage(
                                        input_tokens=item["token_usage"]["input_tokens"],
                                        output_tokens=item["token_usage"]["output_tokens"],
                                        total_tokens=item["token_usage"]["total_tokens"],
                                    )
                                    if item.get("token_usage") is not None
                                    else None
                                ),
                                unreported_request_count=item.get(
                                    "unreported_request_count", 0
                                ),
                            )
                            for item in (row.payload.get("stats") or {}).get(
                                "model_usage", ()
                            )
                        ),
                        prompt_versions=(row.payload.get("stats") or {}).get(
                            "prompt_versions", {}
                        ),
                    ),
                    status=row.payload["status"],
                    phase=row.payload["phase"],
                    processed_document_count=row.payload["processed_document_count"],
                    total_document_count=row.payload["total_document_count"],
                    current_document_id=row.payload.get("current_document_id"),
                    progress_message=row.payload.get("progress_message"),
                    error_code=row.payload.get("error_code"),
                    error_message=row.payload.get("error_message"),
                    created_at=_datetime_or_none(row.payload.get("created_at")),
                    started_at=_datetime_or_none(row.payload.get("started_at")),
                    completed_at=_datetime_or_none(row.payload.get("completed_at")),
                    diagnostics=tuple(row.payload.get("diagnostics", ())),
                    origin=row.payload.get("origin", "system_generated"),
                    scientific_record_source=row.payload.get(
                        "scientific_record_source",
                        (
                            "experiment_graph"
                            if row.payload.get("origin", "system_generated")
                            == "system_generated"
                            else "authored_snapshot"
                        ),
                    ),
                    source_analysis_version=row.payload.get("source_analysis_version"),
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                    abstention_reason=row.payload.get("abstention_reason"),
                    abstention_note=row.payload.get("abstention_note"),
                ),
                stats=stats,
                model_name=model_name,
                prompt_versions=dict(prompt_versions),
                diagnostics=diagnostics,
            )
            row.status = analysis.status
            previous = dict(row.payload or {})
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            for key in ("paper_contributions", "evidence_records", "findings"):
                if key in previous:
                    next_analysis_payload[key] = previous[key]
            row.payload = next_analysis_payload
            row.updated_at = datetime.now(timezone.utc)
            return analysis

    async def fail_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        job: ObjectiveAnalysisJobSnapshot,
        error_code: str,
        error_message: str,
        expected_status: str | None = None,
        contributions: tuple[PaperContribution, ...] = (),
    ) -> ObjectiveAnalysis:
        async with AsyncSessionLocal() as db, db.begin():
            if (workspace_id, objective_id, analysis_version) != job.analysis.key:
                raise ValueError("analysis mutation belongs to another job")
            await self.lock_analysis_job(db, job)
            row = await self._locked_analysis(db, *job.analysis.key)
            analysis = ObjectiveAnalysis(
                workspace_id=row.payload["workspace_id"],
                objective_id=row.payload["objective_id"],
                analysis_version=row.payload["analysis_version"],
                document_inputs=tuple(
                    (
                        PreparedDocumentInput(
                            document_id=item["document_id"],
                            preparation_fingerprint=item["preparation_fingerprint"],
                        )
                        for item in row.payload.get("document_inputs", ())
                    )
                ),
                pipeline_version=row.payload["pipeline_version"],
                model_name=row.payload.get("model_name"),
                prompt_versions=row.payload.get("prompt_versions", {}),
                stats=ExecutionStats(
                    duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                    model_usage=tuple(
                        ModelUsage(
                            model_name=item["model_name"],
                            request_count=item["request_count"],
                            token_usage=(
                                TokenUsage(
                                    input_tokens=item["token_usage"]["input_tokens"],
                                    output_tokens=item["token_usage"]["output_tokens"],
                                    total_tokens=item["token_usage"]["total_tokens"],
                                )
                                if item.get("token_usage") is not None
                                else None
                            ),
                            unreported_request_count=item.get(
                                "unreported_request_count", 0
                            ),
                        )
                        for item in (row.payload.get("stats") or {}).get("model_usage", ())
                    ),
                    prompt_versions=(row.payload.get("stats") or {}).get(
                        "prompt_versions", {}
                    ),
                ),
                status=row.payload["status"],
                phase=row.payload["phase"],
                processed_document_count=row.payload["processed_document_count"],
                total_document_count=row.payload["total_document_count"],
                current_document_id=row.payload.get("current_document_id"),
                progress_message=row.payload.get("progress_message"),
                error_code=row.payload.get("error_code"),
                error_message=row.payload.get("error_message"),
                created_at=_datetime_or_none(row.payload.get("created_at")),
                started_at=_datetime_or_none(row.payload.get("started_at")),
                completed_at=_datetime_or_none(row.payload.get("completed_at")),
                diagnostics=tuple(row.payload.get("diagnostics", ())),
                origin=row.payload.get("origin", "system_generated"),
                scientific_record_source=row.payload.get(
                    "scientific_record_source",
                    (
                        "experiment_graph"
                        if row.payload.get("origin", "system_generated")
                        == "system_generated"
                        else "authored_snapshot"
                    ),
                ),
                source_analysis_version=row.payload.get("source_analysis_version"),
                created_by_user_id=row.payload.get("created_by_user_id"),
                created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                abstention_reason=row.payload.get("abstention_reason"),
                abstention_note=row.payload.get("abstention_note"),
            )
            if expected_status is not None and analysis.status != expected_status:
                return analysis
            key = (workspace_id, objective_id, analysis_version)
            if contributions:
                if any(item.key[:3] != key for item in contributions):
                    raise ValueError("analysis artifact belongs to another version")
                input_documents = {item.document_id for item in analysis.document_inputs}
                if {item.document_id for item in contributions} != input_documents:
                    raise ValueError("paper contributions must cover every analysis input")
                self._write_contributions(row, contributions)
            analysis = analysis.fail(
                error_code=error_code,
                error_message=error_message,
                completed_at=datetime.now(timezone.utc),
            )
            row.status = analysis.status
            previous = dict(row.payload or {})
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            for key in ("paper_contributions", "evidence_records", "findings"):
                if key in previous:
                    next_analysis_payload[key] = previous[key]
            row.payload = next_analysis_payload
            row.updated_at = datetime.now(timezone.utc)
            return analysis


    async def publish_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        job: ObjectiveAnalysisJobSnapshot,
        contributions: tuple[PaperContribution, ...],
        evidence_records: tuple[ObjectiveEvidence, ...],
        findings: tuple[Finding, ...],
        abstention_reason: str | None = None,
        abstention_note: str | None = None,
    ) -> tuple[ResearchObjective, ObjectiveAnalysis]:
        key = (workspace_id, objective_id, analysis_version)
        async with AsyncSessionLocal() as db, db.begin():
            await self.lock_analysis_job(db, job)
            analysis_row = await self._locked_analysis(db, *job.analysis.key)
            if (workspace_id, objective_id, analysis_version) != job.analysis.key:
                raise ValueError("analysis publication belongs to another job")
            await self.check_analysis_inputs(db, job.analysis)
            objective_row = await self._locked_objective(db, workspace_id, objective_id)

            analysis = ObjectiveAnalysis(
                workspace_id=analysis_row.payload["workspace_id"],
                objective_id=analysis_row.payload["objective_id"],
                analysis_version=analysis_row.payload["analysis_version"],
                document_inputs=tuple(
                    (
                        PreparedDocumentInput(
                            document_id=item["document_id"],
                            preparation_fingerprint=item["preparation_fingerprint"],
                        )
                        for item in analysis_row.payload.get("document_inputs", ())
                    )
                ),
                pipeline_version=analysis_row.payload["pipeline_version"],
                model_name=analysis_row.payload.get("model_name"),
                prompt_versions=analysis_row.payload.get("prompt_versions", {}),
                stats=ExecutionStats(
                    duration_ms=(analysis_row.payload.get("stats") or {}).get(
                        "duration_ms"
                    ),
                    model_usage=tuple(
                        ModelUsage(
                            model_name=item["model_name"],
                            request_count=item["request_count"],
                            token_usage=(
                                TokenUsage(
                                    input_tokens=item["token_usage"]["input_tokens"],
                                    output_tokens=item["token_usage"]["output_tokens"],
                                    total_tokens=item["token_usage"]["total_tokens"],
                                )
                                if item.get("token_usage") is not None
                                else None
                            ),
                            unreported_request_count=item.get(
                                "unreported_request_count", 0
                            ),
                        )
                        for item in (analysis_row.payload.get("stats") or {}).get(
                            "model_usage", ()
                        )
                    ),
                    prompt_versions=(analysis_row.payload.get("stats") or {}).get(
                        "prompt_versions", {}
                    ),
                ),
                status=analysis_row.payload["status"],
                phase=analysis_row.payload["phase"],
                processed_document_count=analysis_row.payload["processed_document_count"],
                total_document_count=analysis_row.payload["total_document_count"],
                current_document_id=analysis_row.payload.get("current_document_id"),
                progress_message=analysis_row.payload.get("progress_message"),
                error_code=analysis_row.payload.get("error_code"),
                error_message=analysis_row.payload.get("error_message"),
                created_at=_datetime_or_none(analysis_row.payload.get("created_at")),
                started_at=_datetime_or_none(analysis_row.payload.get("started_at")),
                completed_at=_datetime_or_none(analysis_row.payload.get("completed_at")),
                diagnostics=tuple(analysis_row.payload.get("diagnostics", ())),
                origin=analysis_row.payload.get("origin", "system_generated"),
                scientific_record_source=analysis_row.payload.get(
                    "scientific_record_source",
                    (
                        "experiment_graph"
                        if analysis_row.payload.get("origin", "system_generated")
                        == "system_generated"
                        else "authored_snapshot"
                    ),
                ),
                source_analysis_version=analysis_row.payload.get("source_analysis_version"),
                created_by_user_id=analysis_row.payload.get("created_by_user_id"),
                created_by_tool_call_id=analysis_row.payload.get("created_by_tool_call_id"),
                abstention_reason=analysis_row.payload.get("abstention_reason"),
                abstention_note=analysis_row.payload.get("abstention_note"),
            )
            if analysis.status != "running":
                raise ValueError("only running objective analysis can be published")
            for record in (*contributions, *evidence_records, *findings):
                if record.key[:3] != key:
                    raise ValueError("analysis artifact belongs to another version")
            input_documents = {item.document_id for item in analysis.document_inputs}
            contribution_documents = {item.document_id for item in contributions}
            if contribution_documents != input_documents:
                raise ValueError("paper contributions must cover every analysis input")
            if {item.document_id for item in evidence_records} - contribution_documents:
                raise ValueError("objective evidence lacks owning paper contribution")
            for evidence in evidence_records:
                await self._require_source_locator(db, workspace_id, evidence)
            for finding in findings:
                finding.validate_sources(evidence_records, contributions)

            self._write_contributions(analysis_row, contributions)
            self._write_result_records(analysis_row, evidence_records, findings)
            analysis = replace(
                analysis,
                scientific_record_source=(
                    "legacy_snapshot"
                    if analysis.origin == "system_generated"
                    else "authored_snapshot"
                ),
            )
            analysis = analysis.succeed(
                completed_at=datetime.now(timezone.utc),
                abstention_reason=abstention_reason,
                abstention_note=abstention_note,
            )
            objective = ResearchObjective(
                workspace_id=objective_row.workspace_id,
                objective_id=objective_row.objective_id,
                question=objective_row.payload["question"],
                material_scope=tuple(objective_row.payload.get("material_scope", ())),
                variables=tuple(objective_row.payload.get("variables", ())),
                outcomes=tuple(objective_row.payload.get("outcomes", ())),
                mechanisms=tuple(objective_row.payload.get("mechanisms", ())),
                constraints=tuple(objective_row.payload.get("constraints", ())),
                requested_comparator=objective_row.payload.get("requested_comparator"),
                seed_document_ids=tuple(objective_row.payload.get("seed_document_ids", ())),
                excluded_document_ids=tuple(
                    objective_row.payload.get("excluded_document_ids", ())
                ),
                confidence=objective_row.payload.get("confidence", 0.0),
                reason=objective_row.payload.get("reason"),
                        reading_sources=tuple(objective_row.payload.get("reading_sources", ())),
                source_relationship_ids=tuple(
                    objective_row.payload.get("source_relationship_ids", ())
                ),
                parent_objective_id=objective_row.payload.get("parent_objective_id"),
                parent_analysis_version=objective_row.payload.get(
                    "parent_analysis_version"
                ),
                derivation_basis=tuple(objective_row.payload.get("derivation_basis", ())),
                rank=objective_row.payload.get("rank"),
                confirmation_status=objective_row.payload["confirmation_status"],
                active_analysis_version=objective_row.payload.get(
                    "active_analysis_version"
                ),
                published_analysis_version=objective_row.payload.get(
                    "published_analysis_version"
                ),
                origin=objective_row.payload["origin"],
                created_by_user_id=objective_row.payload.get("created_by_user_id"),
                created_by_tool_call_id=objective_row.payload.get(
                    "created_by_tool_call_id"
                ),
            ).publish_analysis(
                workspace_id=analysis.workspace_id,
                objective_id=analysis.objective_id,
                analysis_version=analysis.analysis_version,
                status=analysis.status,
            )
            analysis_row.status = analysis.status
            previous = dict(analysis_row.payload or {})
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            for key in ("paper_contributions", "evidence_records", "findings"):
                if key in previous:
                    next_analysis_payload[key] = previous[key]
            analysis_row.payload = next_analysis_payload
            analysis_row.updated_at = datetime.now(timezone.utc)
            objective_row.rank = objective.rank or objective_row.rank
            objective_row.origin = objective.origin
            objective_row.created_by_tool_call_id = objective.created_by_tool_call_id
            objective_row.payload = asdict(objective)
            objective_row.updated_at = datetime.now(timezone.utc)
            return objective, analysis

    async def publish_experiment_analysis(
        self,
        db: AsyncSession,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        job: ObjectiveAnalysisJobSnapshot,
        contributions: tuple[PaperContribution, ...] = (),
        abstention_reason: str | None = None,
        abstention_note: str | None = None,
    ) -> tuple[ResearchObjective, ObjectiveAnalysis]:
        """Publish the Objective lifecycle after experiment records are written.

        PaperExperiment, selections, groups, and Findings own the scientific
        records.  This transaction only advances the existing Objective
        analysis state and deliberately does not copy legacy Evidence payloads.
        """

        await self.lock_analysis_job(db, job)
        analysis_row = await self._locked_analysis(db, *job.analysis.key)
        if (workspace_id, objective_id, analysis_version) != job.analysis.key:
            raise ValueError("analysis publication belongs to another job")
        if job.analysis.origin == "system_generated":
            await self.check_analysis_inputs(db, job.analysis)
        objective_row = await self._locked_objective(db, workspace_id, objective_id)

        analysis = ObjectiveAnalysis(
            workspace_id=analysis_row.payload["workspace_id"],
            objective_id=analysis_row.payload["objective_id"],
            analysis_version=analysis_row.payload["analysis_version"],
            document_inputs=tuple(
                (
                    PreparedDocumentInput(
                        document_id=item["document_id"],
                        preparation_fingerprint=item["preparation_fingerprint"],
                    )
                    for item in analysis_row.payload.get("document_inputs", ())
                )
            ),
            pipeline_version=analysis_row.payload["pipeline_version"],
            model_name=analysis_row.payload.get("model_name"),
            prompt_versions=analysis_row.payload.get("prompt_versions", {}),
            stats=ExecutionStats(
                duration_ms=(analysis_row.payload.get("stats") or {}).get("duration_ms"),
                model_usage=tuple(
                    ModelUsage(
                        model_name=item["model_name"],
                        request_count=item["request_count"],
                        token_usage=(
                            TokenUsage(
                                input_tokens=item["token_usage"]["input_tokens"],
                                output_tokens=item["token_usage"]["output_tokens"],
                                total_tokens=item["token_usage"]["total_tokens"],
                            )
                            if item.get("token_usage") is not None
                            else None
                        ),
                        unreported_request_count=item.get("unreported_request_count", 0),
                    )
                    for item in (analysis_row.payload.get("stats") or {}).get(
                        "model_usage", ()
                    )
                ),
                prompt_versions=(analysis_row.payload.get("stats") or {}).get(
                    "prompt_versions", {}
                ),
            ),
            status=analysis_row.payload["status"],
            phase=analysis_row.payload["phase"],
            processed_document_count=analysis_row.payload["processed_document_count"],
            total_document_count=analysis_row.payload["total_document_count"],
            current_document_id=analysis_row.payload.get("current_document_id"),
            progress_message=analysis_row.payload.get("progress_message"),
            error_code=analysis_row.payload.get("error_code"),
            error_message=analysis_row.payload.get("error_message"),
            created_at=_datetime_or_none(analysis_row.payload.get("created_at")),
            started_at=_datetime_or_none(analysis_row.payload.get("started_at")),
            completed_at=_datetime_or_none(analysis_row.payload.get("completed_at")),
            diagnostics=tuple(analysis_row.payload.get("diagnostics", ())),
            origin=analysis_row.payload.get("origin", "system_generated"),
            scientific_record_source=analysis_row.payload.get(
                "scientific_record_source",
                (
                    "experiment_graph"
                    if analysis_row.payload.get("origin", "system_generated")
                    == "system_generated"
                    else "authored_snapshot"
                ),
            ),
            source_analysis_version=analysis_row.payload.get("source_analysis_version"),
            created_by_user_id=analysis_row.payload.get("created_by_user_id"),
            created_by_tool_call_id=analysis_row.payload.get("created_by_tool_call_id"),
            abstention_reason=analysis_row.payload.get("abstention_reason"),
            abstention_note=analysis_row.payload.get("abstention_note"),
        )
        if analysis.status != "running":
            raise ValueError("only running objective analysis can be published")
        if contributions:
            input_documents = {item.document_id for item in analysis.document_inputs}
            contribution_documents = {item.document_id for item in contributions}
            if contribution_documents != input_documents:
                raise ValueError("paper contributions must cover every analysis input")
            if any(
                item.key[:3] != (workspace_id, objective_id, analysis_version)
                for item in contributions
            ):
                raise ValueError("paper contribution belongs to another analysis")
            self._write_contributions(analysis_row, contributions)
        analysis = replace(
            analysis,
            scientific_record_source="experiment_graph",
        )
        analysis = analysis.succeed(
            completed_at=datetime.now(timezone.utc),
            abstention_reason=abstention_reason,
            abstention_note=abstention_note,
        )
        objective = ResearchObjective(
            workspace_id=objective_row.workspace_id,
            objective_id=objective_row.objective_id,
            question=objective_row.payload["question"],
            material_scope=tuple(objective_row.payload.get("material_scope", ())),
            variables=tuple(objective_row.payload.get("variables", ())),
            outcomes=tuple(objective_row.payload.get("outcomes", ())),
            mechanisms=tuple(objective_row.payload.get("mechanisms", ())),
            constraints=tuple(objective_row.payload.get("constraints", ())),
            requested_comparator=objective_row.payload.get("requested_comparator"),
            seed_document_ids=tuple(objective_row.payload.get("seed_document_ids", ())),
            excluded_document_ids=tuple(
                objective_row.payload.get("excluded_document_ids", ())
            ),
            confidence=objective_row.payload.get("confidence", 0.0),
            reason=objective_row.payload.get("reason"),
                        reading_sources=tuple(objective_row.payload.get("reading_sources", ())),
            source_relationship_ids=tuple(
                objective_row.payload.get("source_relationship_ids", ())
            ),
            parent_objective_id=objective_row.payload.get("parent_objective_id"),
            parent_analysis_version=objective_row.payload.get("parent_analysis_version"),
            derivation_basis=tuple(objective_row.payload.get("derivation_basis", ())),
            rank=objective_row.payload.get("rank"),
            confirmation_status=objective_row.payload["confirmation_status"],
            active_analysis_version=objective_row.payload.get("active_analysis_version"),
            published_analysis_version=objective_row.payload.get(
                "published_analysis_version"
            ),
            origin=objective_row.payload["origin"],
            created_by_user_id=objective_row.payload.get("created_by_user_id"),
            created_by_tool_call_id=objective_row.payload.get("created_by_tool_call_id"),
        ).publish_analysis(
            workspace_id=analysis.workspace_id,
            objective_id=analysis.objective_id,
            analysis_version=analysis.analysis_version,
            status=analysis.status,
        )
        analysis_row.status = analysis.status
        previous = dict(analysis_row.payload or {})
        next_analysis_payload = {
            "workspace_id": analysis.workspace_id,
            "objective_id": analysis.objective_id,
            "analysis_version": analysis.analysis_version,
            "document_inputs": [
                {
                    "document_id": document_input.document_id,
                    "preparation_fingerprint": document_input.preparation_fingerprint,
                }
                for document_input in analysis.document_inputs
            ],
            "pipeline_version": analysis.pipeline_version,
            "model_name": analysis.model_name,
            "prompt_versions": dict(analysis.prompt_versions),
            "stats": {
                "duration_ms": analysis.stats.duration_ms,
                "token_usage": (
                    asdict(analysis.stats.token_usage)
                    if analysis.stats.token_usage is not None
                    else None
                ),
                "model_usage": [asdict(item) for item in analysis.stats.model_usage],
                "unreported_request_count": analysis.stats.unreported_request_count,
                "prompt_versions": dict(analysis.stats.prompt_versions),
            },
            "status": analysis.status,
            "phase": analysis.phase,
            "processed_document_count": analysis.processed_document_count,
            "total_document_count": analysis.total_document_count,
            "current_document_id": analysis.current_document_id,
            "progress_message": analysis.progress_message,
            "error_code": analysis.error_code,
            "error_message": analysis.error_message,
            "created_at": (
                analysis.created_at.isoformat() if analysis.created_at is not None else None
            ),
            "started_at": (
                analysis.started_at.isoformat() if analysis.started_at is not None else None
            ),
            "completed_at": (
                analysis.completed_at.isoformat()
                if analysis.completed_at is not None
                else None
            ),
            "origin": analysis.origin,
            "scientific_record_source": analysis.scientific_record_source,
            "source_analysis_version": analysis.source_analysis_version,
            "created_by_user_id": analysis.created_by_user_id,
            "created_by_tool_call_id": analysis.created_by_tool_call_id,
            "abstention_reason": analysis.abstention_reason,
            "abstention_note": analysis.abstention_note,
        }
        next_analysis_payload["diagnostics"] = analysis.diagnostics
        for key in ("paper_contributions", "evidence_records", "findings"):
            if key in previous:
                next_analysis_payload[key] = previous[key]
        analysis_row.payload = next_analysis_payload
        analysis_row.updated_at = datetime.now(timezone.utc)
        objective_row.rank = objective.rank or objective_row.rank
        objective_row.origin = objective.origin
        objective_row.created_by_tool_call_id = objective.created_by_tool_call_id
        objective_row.payload = asdict(objective)
        objective_row.updated_at = datetime.now(timezone.utc)
        return objective, analysis

    async def publish_authored_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        source_analysis_version: int,
        *,
        analysis: ObjectiveAnalysis,
        contributions: tuple[PaperContribution, ...],
        evidence_records: tuple[ObjectiveEvidence, ...],
        findings: tuple[Finding, ...],
    ) -> tuple[ResearchObjective, ObjectiveAnalysis]:
        async with AsyncSessionLocal() as db, db.begin():
            objective_row = await self._locked_objective(
                db, workspace_id, objective_id
            )
            objective = ResearchObjective(
                workspace_id=objective_row.workspace_id,
                objective_id=objective_row.objective_id,
                question=objective_row.payload["question"],
                material_scope=tuple(objective_row.payload.get("material_scope", ())),
                variables=tuple(objective_row.payload.get("variables", ())),
                outcomes=tuple(objective_row.payload.get("outcomes", ())),
                mechanisms=tuple(objective_row.payload.get("mechanisms", ())),
                constraints=tuple(objective_row.payload.get("constraints", ())),
                requested_comparator=objective_row.payload.get("requested_comparator"),
                seed_document_ids=tuple(
                    objective_row.payload.get("seed_document_ids", ())
                ),
                excluded_document_ids=tuple(
                    objective_row.payload.get("excluded_document_ids", ())
                ),
                confidence=objective_row.payload.get("confidence", 0.0),
                reason=objective_row.payload.get("reason"),
                        reading_sources=tuple(objective_row.payload.get("reading_sources", ())),
                source_relationship_ids=tuple(
                    objective_row.payload.get("source_relationship_ids", ())
                ),
                parent_objective_id=objective_row.payload.get("parent_objective_id"),
                parent_analysis_version=objective_row.payload.get(
                    "parent_analysis_version"
                ),
                derivation_basis=tuple(
                    objective_row.payload.get("derivation_basis", ())
                ),
                rank=objective_row.payload.get("rank"),
                confirmation_status=objective_row.payload["confirmation_status"],
                active_analysis_version=objective_row.payload.get(
                    "active_analysis_version"
                ),
                published_analysis_version=objective_row.payload.get(
                    "published_analysis_version"
                ),
                origin=objective_row.payload["origin"],
                created_by_user_id=objective_row.payload.get("created_by_user_id"),
                created_by_tool_call_id=objective_row.payload.get(
                    "created_by_tool_call_id"
                ),
            )
            if objective.published_analysis_version != source_analysis_version:
                raise ValueError("source analysis version is stale")
            source_row = await self._locked_analysis(
                db, workspace_id, objective_id, source_analysis_version
            )
            active_version = (
                objective.active_analysis_version or source_analysis_version
            )
            if active_version != source_analysis_version:
                active_row = await self._locked_analysis(
                    db, workspace_id, objective_id, active_version
                )
                if active_row.status in {"queued", "running"}:
                    raise ValueError("objective analysis is currently running")
            if analysis.analysis_version != active_version + 1:
                raise ValueError("authored analysis version is no longer current")
            if analysis.status != "succeeded" or analysis.origin == "system_generated":
                raise ValueError(
                    "authored analysis must be a completed authored version"
                )
            if analysis.source_analysis_version != source_analysis_version:
                raise ValueError(
                    "authored analysis source version differs from request"
                )
            if source_row.status != "succeeded":
                raise ValueError(
                    "authored analysis requires a succeeded source version"
                )
            for record in (*contributions, *evidence_records, *findings):
                if record.key[:3] != analysis.key:
                    raise ValueError("analysis artifact belongs to another version")
            input_documents = {item.document_id for item in analysis.document_inputs}
            contribution_documents = {item.document_id for item in contributions}
            if contribution_documents != input_documents:
                raise ValueError("paper contributions must cover every analysis input")
            if {item.document_id for item in evidence_records} - contribution_documents:
                raise ValueError("objective evidence lacks owning paper contribution")
            for evidence in evidence_records:
                await self._require_source_locator(db, workspace_id, evidence)
            for finding in findings:
                finding.validate_sources(evidence_records, contributions)

            now = datetime.now(timezone.utc)
            next_analysis_payload = {
                "workspace_id": analysis.workspace_id,
                "objective_id": analysis.objective_id,
                "analysis_version": analysis.analysis_version,
                "document_inputs": [
                    {
                        "document_id": document_input.document_id,
                        "preparation_fingerprint": document_input.preparation_fingerprint,
                    }
                    for document_input in analysis.document_inputs
                ],
                "pipeline_version": analysis.pipeline_version,
                "model_name": analysis.model_name,
                "prompt_versions": dict(analysis.prompt_versions),
                "stats": {
                    "duration_ms": analysis.stats.duration_ms,
                    "token_usage": (
                        asdict(analysis.stats.token_usage)
                        if analysis.stats.token_usage is not None
                        else None
                    ),
                    "model_usage": [
                        asdict(item) for item in analysis.stats.model_usage
                    ],
                    "unreported_request_count": analysis.stats.unreported_request_count,
                    "prompt_versions": dict(analysis.stats.prompt_versions),
                },
                "status": analysis.status,
                "phase": analysis.phase,
                "processed_document_count": analysis.processed_document_count,
                "total_document_count": analysis.total_document_count,
                "current_document_id": analysis.current_document_id,
                "progress_message": analysis.progress_message,
                "error_code": analysis.error_code,
                "error_message": analysis.error_message,
                "created_at": (
                    analysis.created_at.isoformat()
                    if analysis.created_at is not None
                    else None
                ),
                "started_at": (
                    analysis.started_at.isoformat()
                    if analysis.started_at is not None
                    else None
                ),
                "completed_at": (
                    analysis.completed_at.isoformat()
                    if analysis.completed_at is not None
                    else None
                ),
                "origin": analysis.origin,
                "scientific_record_source": analysis.scientific_record_source,
                "source_analysis_version": analysis.source_analysis_version,
                "created_by_user_id": analysis.created_by_user_id,
                "created_by_tool_call_id": analysis.created_by_tool_call_id,
                "abstention_reason": analysis.abstention_reason,
                "abstention_note": analysis.abstention_note,
            }
            next_analysis_payload["diagnostics"] = analysis.diagnostics
            analysis_row = ObjectiveAnalysisORM(
                workspace_id=analysis.workspace_id,
                objective_id=analysis.objective_id,
                analysis_version=analysis.analysis_version,
                status=analysis.status,
                payload=next_analysis_payload,
                created_at=analysis.created_at or now,
                updated_at=now,
            )
            self._write_contributions(analysis_row, contributions)
            self._write_result_records(analysis_row, evidence_records, findings)
            db.add(analysis_row)
            objective = objective.queue_analysis(analysis.analysis_version)
            objective = objective.publish_analysis(
                workspace_id=analysis.workspace_id,
                objective_id=analysis.objective_id,
                analysis_version=analysis.analysis_version,
                status=analysis.status,
            )
            objective_row.rank = objective.rank or objective_row.rank
            objective_row.origin = objective.origin
            objective_row.created_by_tool_call_id = objective.created_by_tool_call_id
            objective_row.payload = asdict(objective)
            objective_row.updated_at = now
            return objective, analysis

    async def publish_agent_evidence(
        self,
        db: AsyncSession,
        *,
        workspace_id: str,
        objective_id: str,
        document_inputs: tuple[PreparedDocumentInput, ...],
        evidence_records: tuple[ObjectiveEvidence, ...],
        user_id: str,
        tool_call_id: str,
    ) -> tuple[int, tuple[str, ...]]:
        """Publish Evidence from a Research Agent Task in the active analysis projection."""

        if not evidence_records:
            raise ValueError("agent Evidence publication requires records")
        objective, queued = await self.queue_analysis(
            workspace_id,
            objective_id,
            document_inputs=document_inputs,
            pipeline_version="research-agent-evidence.v1",
            model_name=None,
            prompt_versions={},
            origin="agent_authored",
            created_by_user_id=user_id,
            created_by_tool_call_id=tool_call_id,
            db=db,
        )
        completed = queued.start(started_at=datetime.now(timezone.utc)).succeed(
            completed_at=datetime.now(timezone.utc)
        )
        if completed.key != evidence_records[0].key[:3]:
            raise ValueError("agent Evidence belongs to another analysis")
        for record in evidence_records:
            if record.key[:3] != completed.key:
                raise ValueError("agent Evidence belongs to another analysis")
            await self._require_source_locator(db, workspace_id, record)
        row = await self._locked_analysis(db, *completed.key)
        row.status = completed.status
        payload = dict(row.payload or {})
        payload.update(
            {
                "status": completed.status,
                "phase": completed.phase,
                "processed_document_count": completed.total_document_count,
                "current_document_id": None,
                "progress_message": completed.progress_message,
                "started_at": completed.started_at.isoformat()
                if completed.started_at is not None
                else None,
                "completed_at": completed.completed_at.isoformat()
                if completed.completed_at is not None
                else None,
                "origin": completed.origin,
                "scientific_record_source": completed.scientific_record_source,
                "created_by_user_id": completed.created_by_user_id,
                "created_by_tool_call_id": completed.created_by_tool_call_id,
            }
        )
        row.payload = payload
        self._write_result_records(row, evidence_records, ())
        row.updated_at = datetime.now(timezone.utc)
        published = objective.publish_analysis(
            workspace_id=workspace_id,
            objective_id=objective_id,
            analysis_version=completed.analysis_version,
            status=completed.status,
        )
        objective_row = await self._locked_objective(db, workspace_id, objective_id)
        objective_row.payload = asdict(published)
        objective_row.updated_at = datetime.now(timezone.utc)
        await db.flush()
        return completed.analysis_version, tuple(record.evidence_id for record in evidence_records)

    async def read_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int | None = None,
    ) -> ObjectiveAnalysis | None:
        async with AsyncSessionLocal() as db:
            if analysis_version is None:
                objective_row = await db.get(
                    ObjectiveResearchORM,
                    (workspace_id, objective_id),
                )
                if objective_row is None:
                    return None
                analysis_version = objective_row.payload.get("active_analysis_version")
            if analysis_version is None:
                return None
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            return (
                ObjectiveAnalysis(
                    workspace_id=row.payload["workspace_id"],
                    objective_id=row.payload["objective_id"],
                    analysis_version=row.payload["analysis_version"],
                    document_inputs=tuple(
                        (
                            PreparedDocumentInput(
                                document_id=item["document_id"],
                                preparation_fingerprint=item["preparation_fingerprint"],
                            )
                            for item in row.payload.get("document_inputs", ())
                        )
                    ),
                    pipeline_version=row.payload["pipeline_version"],
                    model_name=row.payload.get("model_name"),
                    prompt_versions=row.payload.get("prompt_versions", {}),
                    stats=ExecutionStats(
                        duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                        model_usage=tuple(
                            ModelUsage(
                                model_name=item["model_name"],
                                request_count=item["request_count"],
                                token_usage=(
                                    TokenUsage(
                                        input_tokens=item["token_usage"][
                                            "input_tokens"
                                        ],
                                        output_tokens=item["token_usage"][
                                            "output_tokens"
                                        ],
                                        total_tokens=item["token_usage"][
                                            "total_tokens"
                                        ],
                                    )
                                    if item.get("token_usage") is not None
                                    else None
                                ),
                                unreported_request_count=item.get(
                                    "unreported_request_count", 0
                                ),
                            )
                            for item in (row.payload.get("stats") or {}).get(
                                "model_usage", ()
                            )
                        ),
                        prompt_versions=(row.payload.get("stats") or {}).get(
                            "prompt_versions", {}
                        ),
                    ),
                    status=row.payload["status"],
                    phase=row.payload["phase"],
                    processed_document_count=row.payload["processed_document_count"],
                    total_document_count=row.payload["total_document_count"],
                    current_document_id=row.payload.get("current_document_id"),
                    progress_message=row.payload.get("progress_message"),
                    error_code=row.payload.get("error_code"),
                    error_message=row.payload.get("error_message"),
                    created_at=_datetime_or_none(row.payload.get("created_at")),
                    started_at=_datetime_or_none(row.payload.get("started_at")),
                    completed_at=_datetime_or_none(row.payload.get("completed_at")),
                    diagnostics=tuple(row.payload.get("diagnostics", ())),
                    origin=row.payload.get("origin", "system_generated"),
                    scientific_record_source=row.payload.get(
                        "scientific_record_source",
                        (
                            "experiment_graph"
                            if row.payload.get("origin", "system_generated")
                            == "system_generated"
                            else "authored_snapshot"
                        ),
                    ),
                    source_analysis_version=row.payload.get("source_analysis_version"),
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                    abstention_reason=row.payload.get("abstention_reason"),
                    abstention_note=row.payload.get("abstention_note"),
                )
                if row is not None
                else None
            )

    async def read_published_analysis(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> ObjectiveAnalysis | None:
        async with AsyncSessionLocal() as db:
            objective_row = await db.get(
                ObjectiveResearchORM,
                (workspace_id, objective_id),
            )
            if objective_row is None:
                return None
            version = objective_row.payload.get("published_analysis_version")
            if version is None:
                return None
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, version),
            )
            return (
                ObjectiveAnalysis(
                    workspace_id=row.payload["workspace_id"],
                    objective_id=row.payload["objective_id"],
                    analysis_version=row.payload["analysis_version"],
                    document_inputs=tuple(
                        (
                            PreparedDocumentInput(
                                document_id=item["document_id"],
                                preparation_fingerprint=item["preparation_fingerprint"],
                            )
                            for item in row.payload.get("document_inputs", ())
                        )
                    ),
                    pipeline_version=row.payload["pipeline_version"],
                    model_name=row.payload.get("model_name"),
                    prompt_versions=row.payload.get("prompt_versions", {}),
                    stats=ExecutionStats(
                        duration_ms=(row.payload.get("stats") or {}).get("duration_ms"),
                        model_usage=tuple(
                            ModelUsage(
                                model_name=item["model_name"],
                                request_count=item["request_count"],
                                token_usage=(
                                    TokenUsage(
                                        input_tokens=item["token_usage"][
                                            "input_tokens"
                                        ],
                                        output_tokens=item["token_usage"][
                                            "output_tokens"
                                        ],
                                        total_tokens=item["token_usage"][
                                            "total_tokens"
                                        ],
                                    )
                                    if item.get("token_usage") is not None
                                    else None
                                ),
                                unreported_request_count=item.get(
                                    "unreported_request_count", 0
                                ),
                            )
                            for item in (row.payload.get("stats") or {}).get(
                                "model_usage", ()
                            )
                        ),
                        prompt_versions=(row.payload.get("stats") or {}).get(
                            "prompt_versions", {}
                        ),
                    ),
                    status=row.payload["status"],
                    phase=row.payload["phase"],
                    processed_document_count=row.payload["processed_document_count"],
                    total_document_count=row.payload["total_document_count"],
                    current_document_id=row.payload.get("current_document_id"),
                    progress_message=row.payload.get("progress_message"),
                    error_code=row.payload.get("error_code"),
                    error_message=row.payload.get("error_message"),
                    created_at=_datetime_or_none(row.payload.get("created_at")),
                    started_at=_datetime_or_none(row.payload.get("started_at")),
                    completed_at=_datetime_or_none(row.payload.get("completed_at")),
                    diagnostics=tuple(row.payload.get("diagnostics", ())),
                    origin=row.payload.get("origin", "system_generated"),
                    scientific_record_source=row.payload.get(
                        "scientific_record_source",
                        (
                            "experiment_graph"
                            if row.payload.get("origin", "system_generated")
                            == "system_generated"
                            else "authored_snapshot"
                        ),
                    ),
                    source_analysis_version=row.payload.get("source_analysis_version"),
                    created_by_user_id=row.payload.get("created_by_user_id"),
                    created_by_tool_call_id=row.payload.get("created_by_tool_call_id"),
                    abstention_reason=row.payload.get("abstention_reason"),
                    abstention_note=row.payload.get("abstention_note"),
                )
                if row is not None
                else None
            )

    async def list_contributions(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
    ) -> tuple[PaperContribution, ...]:
        async with AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            if row is None:
                return ()
            return tuple(
                PaperContribution(
                    workspace_id=item.get("workspace_id", ""),
                    objective_id=item.get("objective_id", ""),
                    analysis_version=item.get("analysis_version", 0),
                    document_id=item.get("document_id", ""),
                    analysis_status=item.get("analysis_status", "pending"),
                    relevance=item.get("relevance", "uncertain"),
                    paper_role=item.get("paper_role", "uncertain"),
                    contribution_summary=item.get("contribution_summary"),
                    material_match=tuple(item.get("material_match", ())),
                    changed_variables=tuple(item.get("changed_variables", ())),
                    measured_property_scope=tuple(
                        item.get("measured_property_scope", ())
                    ),
                    test_environment_scope=tuple(
                        item.get("test_environment_scope", ())
                    ),
                    exclusion_reason=item.get("exclusion_reason"),
                    warnings=tuple(item.get("warnings", ())),
                    confidence=round(item.get("confidence", 0.0), 4),
                    evidence_disposition=item.get("evidence_disposition"),
                    routed_source_count=item.get("routed_source_count"),
                    extracted_source_count=item.get("extracted_source_count"),
                    comparable_evidence_count=item.get("comparable_evidence_count"),
                    failed_source_count=item.get("failed_source_count"),
                    uninspected_source_count=item.get("uninspected_source_count"),
                    evidence_disposition_reason=item.get("evidence_disposition_reason"),
                    evidence_status_counts=tuple(
                        sorted(item.get("evidence_status_counts", {}).items())
                    ),
                    inspected_source_refs=tuple(
                        (
                            InspectedObjectiveSourceRef(
                                source_kind=source["source_kind"],
                                source_ref=source["source_ref"],
                                source_digest=source.get("source_digest"),
                            )
                            for source in item.get("inspected_source_refs", ())
                        )
                    ),
                )
                for item in (row.payload or {}).get("paper_contributions", ())
            )

    async def list_findings(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[tuple[Finding, ...], int]:
        async with AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            if row is None:
                return (), 0
            records = _sorted_finding_records((row.payload or {}).get("findings", ()))
            total = len(records)
            page = records[max(0, offset) : max(0, offset) + max(1, min(limit, 200))]
            return (
                tuple(
                    Finding(
                        workspace_id=item["workspace_id"],
                        objective_id=item["objective_id"],
                        analysis_version=item["analysis_version"],
                        finding_id=item["finding_id"],
                        statement=item["statement"],
                        factors=tuple(item.get("factors", ())),
                        outcome=item["outcome"],
                        direction=item["direction"],
                        assertion_strength=item["assertion_strength"],
                        attribution_scope=item["attribution_scope"],
                        synthesis_status=item["synthesis_status"],
                        certainty=item["certainty"],
                        display_rank=item["display_rank"],
                        mechanisms=tuple(
                            (
                                FindingMechanismRelation(
                                    source_term=item["source_term"],
                                    relation_type=item["relation_type"],
                                    target_term=item["target_term"],
                                    direction=item["direction"],
                                    assertion_strength=item["assertion_strength"],
                                    supporting_evidence_ids=tuple(
                                        item.get("supporting_evidence_ids", ())
                                    ),
                                )
                                for item in tuple(item.get("mechanisms", ()))
                            )
                        ),
                        scientific_context=ScientificContext(
                            material=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("material", ())
                                )
                            ),
                            sample=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("sample", ())
                                )
                            ),
                            process=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("process", ())
                                )
                            ),
                            test=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("test", ())
                                )
                            ),
                        ),
                        limitations=tuple(item.get("limitations", ())),
                        paper_contributions=tuple(
                            (
                                FindingPaperContribution(
                                    document_id=item["document_id"],
                                    analysis_status=item["analysis_status"],
                                    supporting_evidence_ids=tuple(
                                        item.get("supporting_evidence_ids", ())
                                    ),
                                    contradicting_evidence_ids=tuple(
                                        item.get("contradicting_evidence_ids", ())
                                    ),
                                    context_evidence_ids=tuple(
                                        item.get("context_evidence_ids", ())
                                    ),
                                    condition_boundary_evidence_ids=tuple(
                                        item.get("condition_boundary_evidence_ids", ())
                                    ),
                                )
                                for item in tuple(item.get("paper_contributions", ()))
                            )
                        ),
                        origin=item.get("origin", "system_generated"),
                        source_analysis_version=item.get("source_analysis_version")
                        or None,
                        parent_finding_id=item.get("parent_finding_id"),
                        created_by_user_id=item.get("created_by_user_id"),
                        created_by_tool_call_id=item.get("created_by_tool_call_id"),
                        created_at=_datetime_or_none(item.get("created_at")),
                        warnings=tuple(item.get("warnings", ())),
                        selection_ids=tuple(item.get("selection_ids", ())),
                        comparison_group_ids=tuple(
                            item.get("comparison_group_ids", ())
                        ),
                    )
                    for item in page
                ),
                total,
            )

    async def read_finding(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        finding_id: str,
    ) -> Finding | None:
        async with AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            if row is None:
                return None
            for item in (row.payload or {}).get("findings", ()):
                if item.get("finding_id") == finding_id:
                    return Finding(
                        workspace_id=item["workspace_id"],
                        objective_id=item["objective_id"],
                        analysis_version=item["analysis_version"],
                        finding_id=item["finding_id"],
                        statement=item["statement"],
                        factors=tuple(item.get("factors", ())),
                        outcome=item["outcome"],
                        direction=item["direction"],
                        assertion_strength=item["assertion_strength"],
                        attribution_scope=item["attribution_scope"],
                        synthesis_status=item["synthesis_status"],
                        certainty=item["certainty"],
                        display_rank=item["display_rank"],
                        mechanisms=tuple(
                            (
                                FindingMechanismRelation(
                                    source_term=item["source_term"],
                                    relation_type=item["relation_type"],
                                    target_term=item["target_term"],
                                    direction=item["direction"],
                                    assertion_strength=item["assertion_strength"],
                                    supporting_evidence_ids=tuple(
                                        item.get("supporting_evidence_ids", ())
                                    ),
                                )
                                for item in tuple(item.get("mechanisms", ()))
                            )
                        ),
                        scientific_context=ScientificContext(
                            material=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("material", ())
                                )
                            ),
                            sample=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("sample", ())
                                )
                            ),
                            process=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("process", ())
                                )
                            ),
                            test=tuple(
                                (
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in (
                                        item.get("scientific_context") or {}
                                    ).get("test", ())
                                )
                            ),
                        ),
                        limitations=tuple(item.get("limitations", ())),
                        paper_contributions=tuple(
                            (
                                FindingPaperContribution(
                                    document_id=item["document_id"],
                                    analysis_status=item["analysis_status"],
                                    supporting_evidence_ids=tuple(
                                        item.get("supporting_evidence_ids", ())
                                    ),
                                    contradicting_evidence_ids=tuple(
                                        item.get("contradicting_evidence_ids", ())
                                    ),
                                    context_evidence_ids=tuple(
                                        item.get("context_evidence_ids", ())
                                    ),
                                    condition_boundary_evidence_ids=tuple(
                                        item.get("condition_boundary_evidence_ids", ())
                                    ),
                                )
                                for item in tuple(item.get("paper_contributions", ()))
                            )
                        ),
                        origin=item.get("origin", "system_generated"),
                        source_analysis_version=item.get("source_analysis_version")
                        or None,
                        parent_finding_id=item.get("parent_finding_id"),
                        created_by_user_id=item.get("created_by_user_id"),
                        created_by_tool_call_id=item.get("created_by_tool_call_id"),
                        created_at=_datetime_or_none(item.get("created_at")),
                        warnings=tuple(item.get("warnings", ())),
                        selection_ids=tuple(item.get("selection_ids", ())),
                        comparison_group_ids=tuple(
                            item.get("comparison_group_ids", ())
                        ),
                    )
            return None

    async def list_evidence(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
        *,
        finding_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[tuple[ObjectiveEvidence, ...], int]:
        async with AsyncSessionLocal() as db:
            evidence_ids: set[str] | None = None
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            if row is None:
                return (), 0
            payload = row.payload or {}
            if finding_id is not None:
                finding = next(
                    (
                        item
                        for item in payload.get("findings", ())
                        if item.get("finding_id") == finding_id
                    ),
                    None,
                )
                if finding is None:
                    return (), 0
                evidence_ids = {
                    evidence_id
                    for contribution in finding.get("paper_contributions", ())
                    for field_name in (
                        "supporting_evidence_ids",
                        "contradicting_evidence_ids",
                        "context_evidence_ids",
                    )
                    for evidence_id in contribution.get(field_name, ())
                }
            records = list(payload.get("evidence_records", ()))
            if evidence_ids is not None:
                if not evidence_ids:
                    return (), 0
                records = [
                    item for item in records if item.get("evidence_id") in evidence_ids
                ]
            records.sort(key=lambda item: item["evidence_id"])
            total = len(records)
            page = records[max(0, offset) : max(0, offset) + max(1, min(limit, 500))]
            evidence = []
            for item in page:
                stored_result = item.get("reported_result")
                result = (
                    ScientificResult(
                        outcome=stored_result["outcome"],
                        value=stored_result.get("value"),
                        unit=stored_result.get("unit"),
                        direction=stored_result.get("direction", "unknown"),
                        result_text=stored_result["result_text"],
                        baseline_value=stored_result.get("baseline_value"),
                        target_value=stored_result.get("target_value"),
                        result_kind=stored_result.get("result_kind", "observed"),
                    )
                    if stored_result is not None
                    else None
                )
                comparison = item.get("comparison")
                context = item.get("scientific_context") or {}
                evidence.append(
                    ObjectiveEvidence(
                        workspace_id=item.get("workspace_id", ""),
                        objective_id=item.get("objective_id", ""),
                        analysis_version=item.get("analysis_version", 0),
                        evidence_id=item.get("evidence_id")
                        or objective_scoped_id(
                            "oev",
                            item.get("workspace_id", ""),
                            item.get("objective_id", ""),
                            item.get("analysis_version", 0),
                            item.get("document_id", ""),
                            item.get("source_kind", "text_window"),
                            item.get("source_ref", ""),
                            item.get("evidence_role", "irrelevant"),
                            item.get("semantic_slot")
                            or (result.outcome if result else None),
                        ),
                        document_id=item.get("document_id", ""),
                        source_kind=item.get("source_kind", "text_window"),
                        source_ref=item.get("source_ref", ""),
                        source_excerpt=item.get("source_excerpt", ""),
                        page_numbers=tuple(item.get("page_numbers", ())),
                        related_source_refs=tuple(item.get("related_source_refs", ())),
                        evidence_role=item.get("evidence_role", "irrelevant"),
                        selection_status=item.get("selection_status", "candidate"),
                        selection_reason=item.get("selection_reason"),
                        changed_variables=tuple(
                            ScientificVariable(
                                name=variable["name"],
                                baseline_value=variable.get("baseline_value"),
                                target_value=variable.get("target_value"),
                                unit=variable.get("unit"),
                            )
                            for variable in item.get("changed_variables", ())
                        ),
                        comparison=(
                            ScientificComparison(
                                baseline_label=comparison["baseline_label"],
                                target_label=comparison["target_label"],
                                axis_names=tuple(comparison["axis_names"]),
                                comparable=comparison["comparable"],
                                incomparability_reasons=tuple(
                                    comparison.get("incomparability_reasons", ())
                                ),
                            )
                            if comparison is not None
                            else None
                        ),
                        reported_result=result,
                        attribution_scope=item.get(
                            "attribution_scope", "not_attributable"
                        ),
                        scientific_context=ScientificContext(
                            **{
                                group: tuple(
                                    ScientificAttribute(
                                        name=attribute["name"],
                                        value=attribute["value"],
                                        unit=attribute["unit"],
                                        context_scope=attribute.get(
                                            "context_scope", "unknown"
                                        ),
                                        applies_to_outcomes=tuple(
                                            attribute.get("applies_to_outcomes", ())
                                        ),
                                    )
                                    for attribute in context.get(group, ())
                                )
                                for group in ("material", "sample", "process", "test")
                            }
                        ),
                        resolution_status=item.get("resolution_status", "unknown"),
                        failure_reason=item.get("failure_reason"),
                        confidence=round(item.get("confidence", 0.0), 4),
                        related_source_refs_explicit="related_source_refs" in item,
                        origin=item.get("origin", "system_generated"),
                        source_analysis_version=item.get("source_analysis_version"),
                        supersedes_evidence_id=item.get("supersedes_evidence_id"),
                        superseded_by_evidence_id=item.get("superseded_by_evidence_id"),
                        created_by_user_id=item.get("created_by_user_id"),
                        created_by_tool_call_id=item.get("created_by_tool_call_id"),
                        created_at=_datetime_or_none(item.get("created_at")),
                        authoring_note=item.get("authoring_note"),
                        warnings=tuple(item.get("warnings", ())),
                    )
                )
            return tuple(evidence), total

    @staticmethod
    def _write_contributions(
        row: ObjectiveAnalysisORM,
        contributions: tuple[PaperContribution, ...],
    ) -> None:
        payload = dict(row.payload or {})
        payload["paper_contributions"] = [
            {
                "workspace_id": item.workspace_id,
                "objective_id": item.objective_id,
                "analysis_version": item.analysis_version,
                "document_id": item.document_id,
                "analysis_status": item.analysis_status,
                "relevance": item.relevance,
                "paper_role": item.paper_role,
                "contribution_summary": item.contribution_summary,
                "material_match": list(item.material_match),
                "changed_variables": list(item.changed_variables),
                "measured_property_scope": list(item.measured_property_scope),
                "test_environment_scope": list(item.test_environment_scope),
                "exclusion_reason": item.exclusion_reason,
                "warnings": list(item.warnings),
                "confidence": item.confidence,
                "evidence_disposition": item.evidence_disposition,
                "routed_source_count": item.routed_source_count,
                "extracted_source_count": item.extracted_source_count,
                "comparable_evidence_count": item.comparable_evidence_count,
                "failed_source_count": item.failed_source_count,
                "uninspected_source_count": item.uninspected_source_count,
                "evidence_disposition_reason": item.evidence_disposition_reason,
                "evidence_status_counts": {
                    status: count for status, count in item.evidence_status_counts
                },
                "inspected_source_refs": [
                    {
                        "source_kind": source_ref.source_kind,
                        "source_ref": source_ref.source_ref,
                        "source_digest": source_ref.source_digest,
                    }
                    for source_ref in item.inspected_source_refs
                ],
            }
            for item in contributions
        ]
        row.payload = payload

    @staticmethod
    def _write_result_records(
        row: ObjectiveAnalysisORM,
        evidence_records: tuple[ObjectiveEvidence, ...],
        findings: tuple[Finding, ...],
    ) -> None:
        payload = dict(row.payload or {})
        payload["evidence_records"] = [
            {
                "workspace_id": item.workspace_id,
                "objective_id": item.objective_id,
                "analysis_version": item.analysis_version,
                "evidence_id": item.evidence_id,
                "document_id": item.document_id,
                "source_kind": item.source_kind,
                "source_ref": item.source_ref,
                "source_excerpt": item.source_excerpt,
                "page_numbers": list(item.page_numbers),
                "evidence_role": item.evidence_role,
                "selection_status": item.selection_status,
                "selection_reason": item.selection_reason,
                "evidence_status": item.evidence_status,
                "evidence_status_reason": item.evidence_status_reason,
                "changed_variables": [
                    {
                        "name": variable.name,
                        "baseline_value": variable.baseline_value,
                        "target_value": variable.target_value,
                        "unit": variable.unit,
                    }
                    for variable in item.changed_variables
                ],
                "comparison": (
                    {
                        "baseline_label": item.comparison.baseline_label,
                        "target_label": item.comparison.target_label,
                        "axis_names": list(item.comparison.axis_names),
                        "comparable": item.comparison.comparable,
                        "incomparability_reasons": list(
                            item.comparison.incomparability_reasons
                        ),
                    }
                    if item.comparison
                    else None
                ),
                "reported_result": (
                    {
                        "outcome": item.reported_result.outcome,
                        "value": item.reported_result.value,
                        "baseline_value": item.reported_result.baseline_value,
                        "target_value": item.reported_result.target_value,
                        "unit": item.reported_result.unit,
                        "direction": item.reported_result.direction,
                        "result_text": item.reported_result.result_text,
                        "result_kind": item.reported_result.result_kind,
                    }
                    if item.reported_result
                    else None
                ),
                "attribution_scope": item.attribution_scope,
                "scientific_context": {
                    "material": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.material
                    ],
                    "sample": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.sample
                    ],
                    "process": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.process
                    ],
                    "test": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.test
                    ],
                },
                "resolution_status": item.resolution_status,
                "failure_reason": item.failure_reason,
                "confidence": item.confidence,
                "origin": item.origin,
                "source_analysis_version": item.source_analysis_version,
                "supersedes_evidence_id": item.supersedes_evidence_id,
                "superseded_by_evidence_id": item.superseded_by_evidence_id,
                "created_by_user_id": item.created_by_user_id,
                "created_by_tool_call_id": item.created_by_tool_call_id,
                "created_at": (
                    item.created_at.isoformat() if item.created_at is not None else None
                ),
                "authoring_note": item.authoring_note,
                **({"warnings": list(item.warnings)} if item.warnings else {}),
                **(
                    {
                        "related_source_refs": [
                            dict(item) for item in item.related_source_refs
                        ]
                    }
                    if item.related_source_refs or item.related_source_refs_explicit
                    else {}
                ),
            }
            for item in evidence_records
        ]
        payload["findings"] = [
            {
                "workspace_id": item.workspace_id,
                "objective_id": item.objective_id,
                "analysis_version": item.analysis_version,
                "finding_id": item.finding_id,
                "statement": item.statement,
                "factors": list(item.factors),
                "outcome": item.outcome,
                "direction": item.direction,
                "assertion_strength": item.assertion_strength,
                "attribution_scope": item.attribution_scope,
                "synthesis_status": item.synthesis_status,
                "certainty": item.certainty,
                "display_rank": item.display_rank,
                "mechanisms": [
                    {
                        "source_term": mechanism.source_term,
                        "relation_type": mechanism.relation_type,
                        "target_term": mechanism.target_term,
                        "direction": mechanism.direction,
                        "assertion_strength": mechanism.assertion_strength,
                        "supporting_evidence_ids": list(
                            mechanism.supporting_evidence_ids
                        ),
                    }
                    for mechanism in item.mechanisms
                ],
                "scientific_context": {
                    "material": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.material
                    ],
                    "sample": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.sample
                    ],
                    "process": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.process
                    ],
                    "test": [
                        {
                            "name": attribute.name,
                            "value": attribute.value,
                            "unit": attribute.unit,
                            **(
                                {"context_scope": attribute.context_scope}
                                if attribute.context_scope != "unknown"
                                else {}
                            ),
                            **(
                                {
                                    "applies_to_outcomes": list(
                                        attribute.applies_to_outcomes
                                    )
                                }
                                if attribute.applies_to_outcomes
                                else {}
                            ),
                        }
                        for attribute in item.scientific_context.test
                    ],
                },
                "limitations": list(item.limitations),
                "paper_contributions": [
                    {
                        "document_id": contribution.document_id,
                        "analysis_status": contribution.analysis_status,
                        "supporting_evidence_ids": list(
                            contribution.supporting_evidence_ids
                        ),
                        "contradicting_evidence_ids": list(
                            contribution.contradicting_evidence_ids
                        ),
                        "context_evidence_ids": list(contribution.context_evidence_ids),
                        "condition_boundary_evidence_ids": list(
                            contribution.condition_boundary_evidence_ids
                        ),
                    }
                    for contribution in item.paper_contributions
                ],
                "origin": item.origin,
                "source_analysis_version": item.source_analysis_version,
                "parent_finding_id": item.parent_finding_id,
                "created_by_user_id": item.created_by_user_id,
                "created_by_tool_call_id": item.created_by_tool_call_id,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                **(
                    {"selection_ids": list(item.selection_ids)}
                    if item.selection_ids
                    else {}
                ),
                **(
                    {"comparison_group_ids": list(item.comparison_group_ids)}
                    if item.comparison_group_ids
                    else {}
                ),
                **({"warnings": list(item.warnings)} if item.warnings else {}),
            }
            for item in findings
        ]
        row.payload = payload

    @staticmethod
    async def _locked_objective(
        db: AsyncSession,
        workspace_id: str,
        objective_id: str,
    ) -> ObjectiveResearchORM:
        row = await db.scalar(
            select(ObjectiveResearchORM)
            .where(
                ObjectiveResearchORM.workspace_id == workspace_id,
                ObjectiveResearchORM.objective_id == objective_id,
            )
            .with_for_update()
        )
        if row is None:
            raise ResourceNotFoundException(
                "The research Objective was not found.",
                data={"code": "objective_not_found", "workspace_id": workspace_id, "objective_id": objective_id},
            )
        return row

    @staticmethod
    async def _locked_analysis(
        db: AsyncSession,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
    ) -> ObjectiveAnalysisORM:
        row = await db.scalar(
            select(ObjectiveAnalysisORM)
            .where(
                ObjectiveAnalysisORM.workspace_id == workspace_id,
                ObjectiveAnalysisORM.objective_id == objective_id,
                ObjectiveAnalysisORM.analysis_version == analysis_version,
            )
            .with_for_update()
        )
        if row is None:
            raise FileNotFoundError(
                "objective analysis not found: "
                f"{workspace_id}/{objective_id}/{analysis_version}"
            )
        return row

    @staticmethod
    async def _require_source_locator(
        db: AsyncSession,
        workspace_id: str,
        evidence: ObjectiveEvidence,
    ) -> None:
        row = await db.scalar(
            select(DocumentPreparationORM).where(
                DocumentPreparationORM.document_id == evidence.document_id,
            )
        )
        if row is None:
            raise FileNotFoundError(
                f"source document not found: {workspace_id}/{evidence.document_id}"
            )
        artifact = dict(row.artifact_json or {})
        source_rows = {
            "text_window": artifact.get("blocks") or [],
            "table": artifact.get("tables") or [],
            "figure": artifact.get("figures") or [],
        }.get(evidence.source_kind)
        if source_rows is None:
            raise ValueError(
                f"unsupported objective evidence source kind: {evidence.source_kind}"
            )
        identity_key = {
            "text_window": "block_id",
            "table": "table_id",
            "figure": "figure_id",
        }[evidence.source_kind]
        if not any(item[identity_key] == evidence.source_ref for item in source_rows):
            raise FileNotFoundError(
                "objective evidence source not found: "
                f"{workspace_id}/{evidence.document_id}/"
                f"{evidence.source_kind}/{evidence.source_ref}"
            )


def _sorted_finding_records(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        values or (),
        key=lambda item: (
            item["display_rank"] or 0,
            item["finding_id"],
        ),
    )


__all__ = ["ObjectiveRepository"]


ObjectiveRepo = ObjectiveRepository()
