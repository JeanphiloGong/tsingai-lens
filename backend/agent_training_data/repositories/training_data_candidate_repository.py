"""Current Candidate projection persistence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.redaction import redact_value
from agent_training_data.common.trace import RedactedCandidate
from agent_training_data.repositories.training_data_trace_repository import (
    training_data_trace_repository,
)
from infra.persistence import database
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM


@dataclass(frozen=True)
class CandidateQueryPage:
    items: tuple[TrainingDataCandidateORM, ...]
    total_count: int


@dataclass(frozen=True)
class PublicOperation:
    operation_id: str
    name: str
    status: str
    summary: str | None
    safe_output: str | None
    artifacts: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class CandidateDetail:
    candidate_id: str
    task_id: str
    output_id: str
    task_family: str | None
    completed_at: datetime
    processing_state: str
    split: str
    feedback: tuple[dict[str, Any], ...]
    annotation: dict[str, Any] | None
    decision: dict[str, Any] | None
    messages: tuple[dict[str, Any], ...]
    operations: tuple[PublicOperation, ...]
    citations: tuple[dict[str, Any], ...]


_MAX_DETAIL_TEXT = 800
_ALLOWED_ARTIFACT_KINDS = {"source", "table", "figure", "image", "text"}
_ARTIFACT_TEXT_FIELDS = ("title", "summary", "alt", "heading_path", "caption")


def _short(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = redact_value(value, [], "transcript")
    value = " ".join(value.split())
    return value if len(value) <= _MAX_DETAIL_TEXT else value[: _MAX_DETAIL_TEXT - 3] + "..."


def _artifact_link(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith(
        ("/workspaces/", "/api/v1/workspaces/")
    ):
        return None
    if redact_value(value, [], "transcript.artifact") != value:
        return None
    return value


def _safe_artifacts(item: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    artifacts = item.get("artifacts")
    if not isinstance(artifacts, list):
        return ()
    safe: list[dict[str, Any]] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            continue
        kind = artifact.get("kind")
        artifact_id = artifact.get("artifact_id")
        href = _artifact_link(artifact.get("href"))
        if kind not in _ALLOWED_ARTIFACT_KINDS or not artifact_id or href is None:
            continue
        safe.append(
            {
                "artifact_id": str(artifact_id),
                "kind": kind,
                "href": href,
                "image_url": _artifact_link(artifact.get("image_url")),
                "page": redact_value(artifact.get("page"), [], "transcript.artifact.page"),
                **{key: _short(artifact.get(key)) for key in _ARTIFACT_TEXT_FIELDS},
            }
        )
    return tuple(safe)


def _public_operation(entry: dict[str, Any]) -> PublicOperation:
    return PublicOperation(
        operation_id=str(entry.get("operation_id") or ""),
        name=str(entry.get("tool_name") or ""),
        status="failed" if entry.get("kind") == "error" else "succeeded",
        summary=_short(entry.get("summary")),
        safe_output=_short(entry.get("safe_output")),
        artifacts=_safe_artifacts(entry),
    )


def _public_messages(payload: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    messages = payload.get("messages")
    if not isinstance(messages, (list, tuple)):
        return ()
    return tuple(
        {
            "message_id": str(item.get("message_id") or ""),
            "role": str(item.get("role") or ""),
            "content": _short(item.get("content")) or "",
            "created_at": item.get("created_at"),
        }
        for item in messages
        if isinstance(item, dict) and item.get("role") in {"user", "assistant"}
    )


def _public_citations(payload: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    citations = payload.get("citations")
    if not isinstance(citations, (list, tuple)):
        return ()
    return tuple(
        dict(item)
        for item in citations
        if isinstance(item, dict) and item.get("document_id") and item.get("source_ref")
    )


def _split_for_task(task_id: str) -> str:
    bucket = int.from_bytes(sha256(task_id.encode("utf-8")).digest()[:4], "big") % 100
    if bucket < 10:
        return "test"
    if bucket < 20:
        return "validation"
    return "train"


class TrainingDataCandidateRepository:
    async def read_detail(self, *, candidate_id: str) -> CandidateDetail | None:
        async with database.AsyncSessionLocal() as db:
            candidate = await db.scalar(
                select(TrainingDataCandidateORM).where(
                    TrainingDataCandidateORM.candidate_id == candidate_id
                )
            )
            if candidate is None:
                return None
            trace = await training_data_trace_repository.load_completed_output(
                db,
                task_id=candidate.task_id,
                output_id=candidate.output_id,
            )
            if trace is None:
                return None
            operations = tuple(
                _public_operation(entry)
                for entry in trace.transcript
                if entry.get("kind") in {"tool_result", "error"}
                and entry.get("operation_id")
            )
            payload = candidate.normalized_payload
            return CandidateDetail(
                candidate_id=candidate.candidate_id,
                task_id=candidate.task_id,
                output_id=candidate.output_id,
                task_family=candidate.task_family,
                completed_at=candidate.completed_at,
                processing_state=(
                    "processed" if candidate.status != "failed" else "failed"
                ),
                split=_split_for_task(candidate.task_id),
                feedback=tuple(candidate.feedback or ()),
                annotation=candidate.annotation,
                decision=candidate.decision,
                messages=_public_messages(payload),
                operations=operations,
                citations=_public_citations(payload),
            )
    async def list_all(
        self,
        db: AsyncSession,
        *,
        completed_from: datetime | None,
        completed_to: datetime | None,
        task_families: tuple[str, ...],
        status: str | None,
        offset: int,
        limit: int,
    ) -> CandidateQueryPage:
        scope = select(TrainingDataCandidateORM)
        if completed_from is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at >= completed_from)
        if completed_to is not None:
            scope = scope.where(TrainingDataCandidateORM.completed_at < completed_to)
        if task_families:
            scope = scope.where(TrainingDataCandidateORM.task_family.in_(task_families))
        if status is not None:
            scope = scope.where(TrainingDataCandidateORM.status == status)
        rows = (
            await db.scalars(
                scope.order_by(
                    TrainingDataCandidateORM.completed_at,
                    TrainingDataCandidateORM.candidate_id,
                )
                .offset(offset)
                .limit(limit)
            )
        ).all()
        total_count = await db.scalar(
            select(func.count()).select_from(scope.order_by(None).subquery())
        )
        return CandidateQueryPage(tuple(rows), int(total_count or 0))

    async def list_exportable(
        self,
        db: AsyncSession,
        *,
        completed_from: datetime | None,
        completed_to: datetime | None,
        task_families: tuple[str, ...],
    ) -> tuple[TrainingDataCandidateORM, ...]:
        statement = select(TrainingDataCandidateORM).where(
            TrainingDataCandidateORM.status == "ready",
            TrainingDataCandidateORM.decision["status"].as_string() == "eligible",
        )
        if completed_from is not None:
            statement = statement.where(TrainingDataCandidateORM.completed_at >= completed_from)
        if completed_to is not None:
            statement = statement.where(TrainingDataCandidateORM.completed_at < completed_to)
        if task_families:
            statement = statement.where(TrainingDataCandidateORM.task_family.in_(task_families))
        rows = await db.scalars(
            statement.order_by(
                TrainingDataCandidateORM.completed_at,
                TrainingDataCandidateORM.candidate_id,
            )
        )
        return tuple(rows.all())

    async def read_current(
        self, db: AsyncSession, *, task_id: str, output_id: str
    ) -> TrainingDataCandidateORM | None:
        return await db.scalar(
            select(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.task_id == task_id,
                TrainingDataCandidateORM.output_id == output_id,
            )
        )

    async def read_by_ids(
        self, db: AsyncSession, *, candidate_ids: tuple[str, ...]
    ) -> tuple[TrainingDataCandidateORM, ...]:
        if not candidate_ids:
            return ()
        rows = await db.scalars(
            select(TrainingDataCandidateORM).where(
                TrainingDataCandidateORM.candidate_id.in_(candidate_ids)
            )
        )
        by_id = {row.candidate_id: row for row in rows.all()}
        return tuple(by_id[candidate_id] for candidate_id in candidate_ids if candidate_id in by_id)

    async def replace_current(
        self,
        db: AsyncSession,
        *,
        candidate: RedactedCandidate,
        processing_revision: int,
        feedback_revision: int | None,
        feedback: list[dict],
        now: datetime,
    ) -> None:
        current = await db.scalar(
            select(TrainingDataCandidateORM)
            .where(
                TrainingDataCandidateORM.task_id == candidate.task_id,
                TrainingDataCandidateORM.output_id == candidate.output_id,
            )
            .with_for_update()
        )
        if current is not None and (
            processing_revision < current.processing_revision
            or (
                feedback_revision is not None
                and current.feedback_revision is not None
                and feedback_revision <= current.feedback_revision
            )
        ):
            return
        status = "ready" if not candidate.exclusions else "excluded"
        if current is None:
            db.add(
                TrainingDataCandidateORM(
                    candidate_id=f"candidate_{candidate.task_id}_{candidate.output_id}",
                    task_id=candidate.task_id,
                    output_id=candidate.output_id,
                    processing_revision=processing_revision,
                    feedback_revision=feedback_revision,
                    status=status,
                    normalized_payload=candidate.payload,
                    feedback=feedback,
                    redactions=list(candidate.redactions),
                    exclusions=list(candidate.exclusions),
                    completed_at=candidate.completed_at,
                    task_family=candidate.task_family,
                    created_at=now,
                    updated_at=now,
                )
            )
            return
        current.processing_revision = processing_revision
        if feedback_revision is not None:
            current.feedback_revision = feedback_revision
        current.status = status
        current.normalized_payload = candidate.payload
        current.feedback = feedback
        current.redactions = list(candidate.redactions)
        current.exclusions = list(candidate.exclusions)
        current.completed_at = candidate.completed_at
        current.task_family = candidate.task_family
        current.updated_at = now


training_data_candidate_repository = TrainingDataCandidateRepository()

__all__ = [
    "CandidateDetail",
    "CandidateQueryPage",
    "PublicOperation",
    "TrainingDataCandidateRepository",
    "training_data_candidate_repository",
]
