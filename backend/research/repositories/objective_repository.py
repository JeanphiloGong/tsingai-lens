"""PostgreSQL persistence for discovered Research Objectives and analysis state."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Mapping

from research.discovery.domain.objective import (
    ObjectiveFactSet,
    PaperStudyDisposition,
    PaperStudyDispositionStatus,
    PreparedDocumentInput,
)
from exceptions import ResourceConflictException, ResourceNotFoundException
from infra.execution_stats import ExecutionStats, ModelUsage, TokenUsage
from infra.persistence import database
from infra.persistence.postgres.models.objective import (
    ObjectiveLegacyArchiveORM,
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
)
from infra.persistence.postgres.models.workspace import WorkspaceORM
from research.domain.objective import ResearchObjective
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


OBJECTIVE_ANALYSIS_STATUSES = frozenset({"queued", "running", "succeeded", "failed"})
OBJECTIVE_ANALYSIS_STATUS_TRANSITIONS = {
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
    analysis_contract_version: str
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
    disposition: str | None = None
    reasons: tuple[str, ...] = ()
    coverage: tuple[Mapping[str, Any], ...] = ()
    gaps: tuple[Mapping[str, Any], ...] = ()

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
        if not self.analysis_contract_version:
            raise ValueError("objective analysis requires an analysis contract version")
        if self.origin == "system_generated":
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
            if self.scientific_record_source != "experiment_graph":
                raise ValueError("authored analysis requires an experiment graph")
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
            if self.scientific_record_source != "experiment_graph":
                raise ValueError("authored analysis requires an experiment graph")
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
class LegacyObjectiveAnalysisSnapshot:
    """Read-only historical Objective payload preserved across the cutover."""

    workspace_id: str
    objective_id: str
    analysis_version: int
    status: str
    payload: dict[str, Any]
    source: str
    archive_digest: str | None = None


@dataclass(frozen=True)
class StoredObjective:
    objective: ResearchObjective
    created_at: datetime | None = None
    updated_at: datetime | None = None


def _objective_from_row(row: ObjectiveResearchORM) -> ResearchObjective:
    payload = row.payload or {}
    return ResearchObjective(
        workspace_id=row.workspace_id,
        objective_id=row.objective_id,
        question=payload["question"],
        material_scope=tuple(payload.get("material_scope", ())),
        variables=tuple(payload.get("variables", ())),
        outcomes=tuple(payload.get("outcomes", ())),
        mechanisms=tuple(payload.get("mechanisms", ())),
        constraints=tuple(payload.get("constraints", ())),
        requested_comparator=payload.get("requested_comparator"),
        seed_document_ids=tuple(payload.get("seed_document_ids", ())),
        excluded_document_ids=tuple(payload.get("excluded_document_ids", ())),
        confidence=payload.get("confidence", 0.0),
        reason=payload.get("reason"),
        reading_sources=tuple(payload.get("reading_sources", ())),
        source_relationship_ids=tuple(payload.get("source_relationship_ids", ())),
        parent_objective_id=payload.get("parent_objective_id"),
        parent_analysis_version=payload.get("parent_analysis_version"),
        derivation_basis=tuple(payload.get("derivation_basis", ())),
        rank=payload.get("rank"),
        confirmation_status=payload.get("confirmation_status", "candidate"),
        active_analysis_version=payload.get("active_analysis_version"),
        published_analysis_version=payload.get("published_analysis_version"),
        origin=payload.get("origin", row.origin),
        created_by_user_id=payload.get("created_by_user_id"),
        created_by_tool_call_id=payload.get("created_by_tool_call_id"),
    )


def _checked_payload(payload, workspace_id, objective_id, version, status):
    if not isinstance(payload, dict) or any(
        key in payload and payload[key] != expected
        for key, expected in (
            ("collection_id", workspace_id), ("workspace_id", workspace_id),
            ("objective_id", objective_id), ("analysis_version", version), ("status", status),
        )
    ):
        raise ResourceConflictException("Analysis identity mismatch.", data={"code": "analysis_snapshot_identity_invalid"})
    return payload


def checked_archive_analysis(archive: ObjectiveLegacyArchiveORM) -> LegacyObjectiveAnalysisSnapshot:
    record = archive.record_payload
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if (
        not isinstance(record, dict) or archive.source_table != "objective_analyses"
        or archive.record_kind != "objective_analysis"
        or archive.source_migration_revision != "20261207_0117"
        or sha256(encoded.encode()).hexdigest() != archive.payload_digest
        or record.get("workspace_id") != archive.workspace_id
        or record.get("objective_id") != archive.objective_id
        or type(record.get("analysis_version")) is not int
        or record["analysis_version"] < 1 or str(record["analysis_version"]) != archive.record_key
        or record.get("status") not in OBJECTIVE_ANALYSIS_STATUSES
    ):
        raise ResourceConflictException("Invalid archived analysis.", data={"code": "analysis_archive_invalid"})
    return LegacyObjectiveAnalysisSnapshot(
        workspace_id=archive.workspace_id, objective_id=archive.objective_id,
        analysis_version=record["analysis_version"], status=record["status"],
        payload=_checked_payload(record.get("payload"), archive.workspace_id, archive.objective_id,
                                 record["analysis_version"], record["status"]),
        source="objective_legacy_archive", archive_digest=archive.payload_digest,
    )


def _analysis_from_row(row: ObjectiveAnalysisORM) -> ObjectiveAnalysis:
    payload = _checked_payload(row.payload, row.workspace_id, row.objective_id,
                               row.analysis_version, row.status)
    stats = payload.get("stats") or {}
    return ObjectiveAnalysis(
        workspace_id=row.workspace_id,
        objective_id=row.objective_id,
        analysis_version=row.analysis_version,
        document_inputs=tuple(
            PreparedDocumentInput(
                document_id=item["document_id"],
                preparation_fingerprint=item["preparation_fingerprint"],
            )
            for item in payload.get("document_inputs", ())
        ),
        analysis_contract_version=payload.get(
            "analysis_contract_version", payload.get("pipeline_version", "")
        ),
        model_name=payload.get("model_name"),
        prompt_versions=dict(payload.get("prompt_versions", {})),
        stats=ExecutionStats(
            duration_ms=stats.get("duration_ms"),
            model_usage=tuple(
                ModelUsage(
                    model_name=item["model_name"],
                    request_count=item["request_count"],
                    token_usage=(
                        TokenUsage(**item["token_usage"])
                        if item.get("token_usage") is not None
                        else None
                    ),
                    unreported_request_count=item.get("unreported_request_count", 0),
                )
                for item in stats.get("model_usage", ())
            ),
            prompt_versions=dict(stats.get("prompt_versions", {})),
        ),
        status=payload.get("status", row.status),
        phase=payload.get("phase", "queued"),
        processed_document_count=payload.get("processed_document_count", 0),
        total_document_count=payload.get("total_document_count", 0),
        current_document_id=payload.get("current_document_id"),
        progress_message=payload.get("progress_message"),
        error_code=payload.get("error_code"),
        error_message=payload.get("error_message"),
        created_at=_datetime_or_none(payload.get("created_at")),
        started_at=_datetime_or_none(payload.get("started_at")),
        completed_at=_datetime_or_none(payload.get("completed_at")),
        diagnostics=tuple(payload.get("diagnostics", ())),
        origin=payload.get("origin", "system_generated"),
        scientific_record_source=payload.get("scientific_record_source", "experiment_graph"),
        source_analysis_version=payload.get("source_analysis_version"),
        created_by_user_id=payload.get("created_by_user_id"),
        created_by_tool_call_id=payload.get("created_by_tool_call_id"),
        abstention_reason=payload.get("abstention_reason"),
        abstention_note=payload.get("abstention_note"),
        disposition=payload.get("disposition"),
        reasons=tuple(payload.get("reasons") or ()),
        coverage=tuple(payload.get("coverage") or ()),
        gaps=tuple(payload.get("gaps") or ()),
    )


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
        session_context = database.AsyncSessionLocal.begin() if db is None else nullcontext(db)
        async with session_context as session:
            workspace = await session.get(WorkspaceORM, workspace_id, with_for_update=True)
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

            rows = tuple(
                await session.scalars(
                    select(ObjectiveResearchORM).where(
                        ObjectiveResearchORM.workspace_id == workspace_id,
                        ObjectiveResearchORM.origin == "system_discovered",
                    )
                )
            )
            retained = set(objective_ids)
            for row in rows:
                if row.objective_id not in retained and (row.payload or {}).get(
                    "confirmation_status", "candidate"
                ) == "candidate":
                    await session.delete(row)

            for objective in facts.research_objectives:
                row = await session.get(
                    ObjectiveResearchORM,
                    (workspace_id, objective.objective_id),
                )
                if row is None:
                    session.add(
                        ObjectiveResearchORM(
                            workspace_id=workspace_id,
                            objective_id=objective.objective_id,
                            rank=objective.rank or 1,
                            origin=objective.origin,
                            created_by_tool_call_id=objective.created_by_tool_call_id,
                            payload=asdict(objective),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    continue
                if row.origin != "system_discovered":
                    raise ValueError("research objective identity collision")
                current = _objective_from_row(row)
                updated = replace(
                    objective,
                    confirmation_status=current.confirmation_status,
                    active_analysis_version=current.active_analysis_version,
                    published_analysis_version=current.published_analysis_version,
                )
                row.rank = updated.rank or row.rank
                row.payload = asdict(updated)
                row.updated_at = now

    async def read(self, workspace_id: str) -> ObjectiveFactSet:
        async with database.AsyncSessionLocal() as db:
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
            by_id = {row.objective_id: _objective_from_row(row) for row in rows}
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
                    by_id[item]
                    for item in workspace.discovery_objective_ids
                    if item in by_id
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

    async def list_objectives(self, workspace_id: str) -> tuple[ResearchObjective, ...]:
        return tuple(item.objective for item in await self.list_objective_records(workspace_id))

    async def list_objective_records(
        self,
        workspace_id: str,
    ) -> tuple[StoredObjective, ...]:
        async with database.AsyncSessionLocal() as db:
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
                StoredObjective(_objective_from_row(row), row.created_at, row.updated_at)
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
        if objective.created_by_user_id != created_by_user_id or objective.created_by_tool_call_id != created_by_tool_call_id:
            raise ValueError("authored candidate provenance does not match the request")
        now = datetime.now(timezone.utc)
        async with database.AsyncSessionLocal() as db, db.begin():
            prior = await db.scalar(
                select(ObjectiveResearchORM).where(
                    ObjectiveResearchORM.created_by_tool_call_id == created_by_tool_call_id
                )
            )
            if prior is not None:
                existing = _objective_from_row(prior)
                if existing != replace(objective, rank=existing.rank):
                    raise ResourceConflictException(
                        data={"code": "objective_candidate_identity_conflict"}
                    )
                return existing
            collision = await db.get(
                ObjectiveResearchORM,
                (objective.workspace_id, objective.objective_id),
            )
            if collision is not None:
                raise ResourceConflictException(
                    data={"code": "objective_candidate_identity_conflict"}
                )
            maximum_rank = await db.scalar(
                select(func.max(ObjectiveResearchORM.rank)).where(
                    ObjectiveResearchORM.workspace_id == objective.workspace_id
                )
            )
            created = replace(objective, rank=int(maximum_rank or 0) + 1)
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

    async def read_objective(self, workspace_id: str, objective_id: str) -> ResearchObjective | None:
        async with database.AsyncSessionLocal() as db:
            row = await db.get(ObjectiveResearchORM, (workspace_id, objective_id))
            return _objective_from_row(row) if row is not None else None

    async def read_objective_record(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> StoredObjective | None:
        async with database.AsyncSessionLocal() as db:
            row = await db.get(ObjectiveResearchORM, (workspace_id, objective_id))
            return (
                StoredObjective(_objective_from_row(row), row.created_at, row.updated_at)
                if row is not None
                else None
            )

    async def confirm_objective(self, workspace_id: str, objective_id: str) -> ResearchObjective:
        async with database.AsyncSessionLocal() as db, db.begin():
            row = await db.scalar(
                select(ObjectiveResearchORM)
                .where(
                    ObjectiveResearchORM.workspace_id == workspace_id,
                    ObjectiveResearchORM.objective_id == objective_id,
                )
                .with_for_update()
            )
            if row is None:
                raise ResourceNotFoundException(data={"code": "objective_not_found"})
            objective = _objective_from_row(row)
            confirmed = objective.confirm()
            row.payload = asdict(confirmed)
            row.updated_at = datetime.now(timezone.utc)
            return confirmed

    async def read_legacy_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int,
    ) -> LegacyObjectiveAnalysisSnapshot | None:
        """Read a historical snapshot without applying experiment-graph invariants."""

        if analysis_version < 1:
            raise ValueError("analysis_version must be positive")
        async with database.AsyncSessionLocal() as db:
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            if row is not None:
                payload = _checked_payload(row.payload, workspace_id, objective_id,
                                           analysis_version, row.status)
                if payload.get("scientific_record_source") == "legacy_snapshot":
                    return LegacyObjectiveAnalysisSnapshot(
                        workspace_id=workspace_id,
                        objective_id=objective_id,
                        analysis_version=analysis_version,
                        status=row.status,
                        payload=payload,
                        source="current_analysis",
                    )
                return None
            if await db.get(ObjectiveResearchORM, (workspace_id, objective_id)) is None:
                return None
            archived = await db.scalar(
                select(ObjectiveLegacyArchiveORM)
                .where(
                    ObjectiveLegacyArchiveORM.workspace_id == workspace_id,
                    ObjectiveLegacyArchiveORM.objective_id == objective_id,
                    ObjectiveLegacyArchiveORM.record_kind == "objective_analysis",
                    ObjectiveLegacyArchiveORM.record_key == str(analysis_version),
                )
            )
            if archived is None:
                return None
            snapshot = checked_archive_analysis(archived)
            if snapshot.payload.get("scientific_record_source") != "legacy_snapshot":
                return None
            return snapshot

    async def read_analysis(
        self,
        workspace_id: str,
        objective_id: str,
        analysis_version: int | None = None,
    ) -> ObjectiveAnalysis | None:
        async with database.AsyncSessionLocal() as db:
            if analysis_version is None:
                objective = await db.get(ObjectiveResearchORM, (workspace_id, objective_id))
                if objective is None:
                    return None
                analysis_version = (objective.payload or {}).get("active_analysis_version")
            if analysis_version is None:
                return None
            row = await db.get(
                ObjectiveAnalysisORM,
                (workspace_id, objective_id, analysis_version),
            )
            return _analysis_from_row(row) if row is not None else None

    async def publish_analysis(
        self, db: AsyncSession, analysis: ObjectiveAnalysisORM,
    ) -> None:
        objective_row = await db.get(
            ObjectiveResearchORM, (analysis.workspace_id, analysis.objective_id),
            with_for_update=True,
        )
        published = _objective_from_row(objective_row).publish_analysis(
            workspace_id=analysis.workspace_id, objective_id=analysis.objective_id,
            analysis_version=analysis.analysis_version, status=analysis.status,
        )
        objective_row.payload = {
            **objective_row.payload, "published_analysis_version": published.published_analysis_version,
        }
        objective_row.updated_at = analysis.updated_at

    async def read_published_analysis(
        self,
        workspace_id: str,
        objective_id: str,
    ) -> ObjectiveAnalysis | None:
        async with database.AsyncSessionLocal() as db:
            objective = await db.get(ObjectiveResearchORM, (workspace_id, objective_id))
            if objective is None:
                return None
            version = (objective.payload or {}).get("published_analysis_version")
            if version is None:
                return None
            row = await db.get(ObjectiveAnalysisORM, (workspace_id, objective_id, version))
            return _analysis_from_row(row) if row is not None else None


ObjectiveRepo = ObjectiveRepository()

__all__ = [
    "LegacyObjectiveAnalysisSnapshot",
    "ObjectiveAnalysis",
    "ObjectiveRepository",
    "ObjectiveLegacyArchiveORM",
    "ObjectiveRepo",
    "StoredObjective",
]
