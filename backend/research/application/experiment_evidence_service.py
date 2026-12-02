"""Validate Agent Task experiment drafts and publish Research revisions."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from pydantic import ValidationError

from application.core.objectives.analysis.paper_experiment_contract import (
    PaperExperimentModelOutput,
    bind_model_output,
    parse_paper_experiment_response,
    reconcile_model_output,
)
from application.core.objectives.analysis.source_extraction import (
    EvidenceExtractionsModelOutput,
)
from domain.core import (
    ObjectiveEvidence,
    PreparedDocumentInput,
    ScientificAttribute,
    ScientificComparison,
    ScientificContext,
    ScientificResult,
    ScientificVariable,
)
from document.repositories.document_repository import DocumentRepo
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence import database
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import (
    DocumentORM,
    DocumentPreparationORM,
)
from infra.persistence.postgres.models.objective import ObjectiveAnalysisORM
from repositories.paper_experiment_repository import PaperExperimentRepository
from repositories.objective_repository import ObjectiveRepo
from research.repositories.work_item_repository import WorkItemRepository
from sqlalchemy import func, select


def _draft_batches(checkpoint: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    raw = checkpoint.get("paper_experiment_drafts")
    if raw is None:
        by_document: dict[str, Mapping[str, Any]] = {}
        for operation in checkpoint.get("operations", ()):
            if not isinstance(operation, Mapping):
                continue
            if operation.get("name") != "propose_paper_experiment_draft":
                continue
            if operation.get("status") != "succeeded":
                continue
            result = operation.get("result")
            data = result.get("data") if isinstance(result, Mapping) else None
            if not isinstance(data, Mapping):
                continue
            draft = data.get("draft")
            if not isinstance(draft, Mapping):
                continue
            document_id = str(data.get("document_id") or "").strip()
            if document_id:
                by_document[document_id] = {
                    "document_id": document_id,
                    "experiments": data.get("experiments"),
                    "source_labels": data.get("source_labels"),
                }
        raw = list(by_document.values())
    if not isinstance(raw, list) or not raw:
        raise RequestInvalidException(
            data={"code": "research_stage_result_invalid"}
        )
    batches = tuple(item for item in raw if isinstance(item, Mapping))
    if len(batches) != len(raw):
        raise RequestInvalidException(
            data={"code": "research_stage_result_invalid"}
        )
    return batches


def _evidence_batches(
    checkpoint: Mapping[str, Any],
) -> tuple[tuple[EvidenceExtractionsModelOutput, Mapping[str, Mapping[str, str]]], ...]:
    batches = []
    for operation in checkpoint.get("operations", ()):
        if not isinstance(operation, Mapping):
            continue
        if operation.get("name") != "propose_evidence_extraction":
            continue
        if operation.get("status") != "succeeded":
            continue
        result = operation.get("result")
        data = result.get("data") if isinstance(result, Mapping) else None
        if not isinstance(data, Mapping):
            continue
        extraction = data.get("extraction")
        labels = data.get("source_labels")
        if not isinstance(extraction, Mapping) or not isinstance(labels, Mapping):
            raise RequestInvalidException(data={"code": "research_evidence_invalid"})
        normalized_labels: dict[str, Mapping[str, str]] = {}
        for label, locator in labels.items():
            if not isinstance(label, str) or not isinstance(locator, Mapping):
                raise RequestInvalidException(
                    data={"code": "research_evidence_source_invalid"}
                )
            source_kind = str(locator.get("source_kind") or "").strip()
            source_ref = str(locator.get("source_ref") or "").strip()
            if not source_kind or not source_ref:
                raise RequestInvalidException(
                    data={
                        "code": "research_evidence_source_invalid",
                        "source_label": label,
                    }
                )
            normalized_labels[label] = {
                "source_kind": source_kind,
                "source_ref": source_ref,
            }
        try:
            parsed = EvidenceExtractionsModelOutput.model_validate(extraction)
        except ValidationError as exc:
            raise RequestInvalidException(
                data={"code": "research_evidence_invalid"}
            ) from exc
        batches.append((parsed, normalized_labels))
    if not batches:
        raise RequestInvalidException(data={"code": "research_evidence_invalid"})
    return tuple(batches)


def _source_reads(
    checkpoint: Mapping[str, Any],
    *,
    document_ids: tuple[str, ...] = (),
) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Collect complete Source content committed by the current Task."""

    allowed_documents = set(document_ids)
    reads: dict[tuple[str, str, str], dict[str, Any]] = {}
    pages: dict[
        tuple[str, str, str, str | None, str | None], list[dict[str, Any]]
    ] = {}

    def add_source(
        data: Mapping[str, Any],
        *,
        source_kind: str,
        source_ref: str,
        content: str,
    ) -> None:
        document_id = str(data.get("document_id") or "").strip()
        if not document_id or (
            allowed_documents and document_id not in allowed_documents
        ):
            return
        content = str(content or "").strip()
        if not content:
            return
        key = (document_id, source_kind, source_ref)
        candidate = {
            **data,
            "document_id": document_id,
            "source_kind": source_kind,
            "source_ref": source_ref,
            "content": content,
        }
        previous = reads.get(key)
        if previous is None or len(content) > len(str(previous.get("content") or "")):
            reads[key] = candidate

    for operation in checkpoint.get("operations", ()):
        if not isinstance(operation, Mapping) or operation.get("status") != "succeeded":
            continue
        result = operation.get("result")
        data = result.get("data") if isinstance(result, Mapping) else None
        if not isinstance(data, Mapping):
            continue
        name = operation.get("name")
        if name == "read_source":
            document_id = str(data.get("document_id") or "").strip()
            source_kind = str(data.get("source_kind") or "").strip()
            source_ref = str(data.get("source_ref") or "").strip()
            content = data.get("content")
            if (
                not document_id
                or not source_kind
                or not source_ref
                or not isinstance(content, str)
            ):
                continue
            page_key = (
                document_id,
                source_kind,
                source_ref,
                str(data.get("source_version") or "").strip() or None,
                str(data.get("source_digest") or "").strip() or None,
            )
            pages.setdefault(page_key, []).append(
                {**data, "offset": data.get("offset", 0), "content": content}
            )
        elif name == "inspect_table":
            table_ref = str(data.get("table_ref") or "").strip()
            if data.get("complete_table") is True and table_ref:
                add_source(
                    data,
                    source_kind="table",
                    source_ref=table_ref,
                    content=str(data.get("table_markdown") or ""),
                )
        elif name == "inspect_document_sources":
            document = data.get("document")
            document_id = (
                str(document.get("document_id") or "").strip()
                if isinstance(document, Mapping)
                else ""
            )
            for source in data.get("sources") or ():
                if not isinstance(source, Mapping):
                    continue
                if source.get("content_truncated") is True:
                    continue
                source_kind = str(source.get("source_kind") or "").strip()
                source_ref = str(source.get("source_ref") or "").strip()
                if not document_id or not source_kind or not source_ref:
                    continue
                add_source(
                    {
                        **source,
                        "document_id": document_id,
                        "source_version": source.get("source_version")
                        or data.get("source_version"),
                    },
                    source_kind=source_kind,
                    source_ref=source_ref,
                    content=str(source.get("content") or ""),
                )

    for (
        document_id,
        source_kind,
        source_ref,
        source_version,
        source_digest,
    ), values in pages.items():
        ordered = sorted(
            (item for item in values if isinstance(item.get("offset"), int)),
            key=lambda item: item["offset"],
        )
        if (
            not ordered
            or ordered[0]["offset"] != 0
            or ordered[-1].get("next_offset") is not None
        ):
            continue
        cursor = 0
        content_parts: list[str] = []
        for item in ordered:
            if item["offset"] != cursor:
                break
            content = item["content"]
            content_parts.append(content)
            cursor += len(content)
        else:
            add_source(
                {
                    **ordered[-1],
                    "document_id": document_id,
                    "source_version": source_version,
                    "source_digest": source_digest,
                },
                source_kind=source_kind,
                source_ref=source_ref,
                content="".join(content_parts),
            )
    return reads


def _scientific_context(value) -> ScientificContext:
    def attributes(items) -> tuple[ScientificAttribute, ...]:
        return tuple(
            ScientificAttribute(
                name=item.name,
                value=item.value,
                unit=item.unit,
                context_scope=item.context_scope,
                applies_to_outcomes=tuple(item.applies_to_outcomes),
            )
            for item in items
        )

    return ScientificContext(
        material=attributes(value.material),
        sample=attributes(value.sample),
        process=attributes(value.process),
        test=attributes(value.test),
    )


def _evidence_record(
    *,
    output,
    source: Mapping[str, Any],
    objective_id: str,
    analysis_version: int,
    user_id: str,
    tool_call_id: str,
    position: int,
    related_sources: tuple[dict[str, Any], ...],
) -> ObjectiveEvidence:
    comparison = output.comparison
    result = output.reported_result
    identity = ":".join(
        (
            objective_id,
            str(analysis_version),
            str(source["document_id"]),
            str(source["source_kind"]),
            str(source["source_ref"]),
            str(position),
        )
    )
    evidence_id = "oev_" + sha256(
        identity.encode()
    ).hexdigest()[:32]
    return ObjectiveEvidence(
        workspace_id=str(source["workspace_id"]),
        objective_id=objective_id,
        analysis_version=analysis_version,
        evidence_id=evidence_id,
        document_id=str(source["document_id"]),
        source_kind=str(source["source_kind"]),
        source_ref=str(source["source_ref"]),
        source_excerpt=str(source.get("content") or source.get("excerpt") or "").strip(),
        page_numbers=(int(source["page"]),) if source.get("page") is not None else (),
        related_source_refs=related_sources,
        evidence_role=output.evidence_role,
        selection_status="extracted",
        selection_reason=None,
        changed_variables=tuple(
            ScientificVariable(
                name=item.name,
                baseline_value=item.baseline_value,
                target_value=item.target_value,
                unit=item.unit,
            )
            for item in output.changed_variables
        ),
        comparison=(
            ScientificComparison(
                baseline_label=comparison.baseline_label,
                target_label=comparison.target_label,
                axis_names=tuple(comparison.axis_names),
                comparable=comparison.comparable,
                incomparability_reasons=tuple(comparison.incomparability_reasons),
            )
            if comparison is not None
            else None
        ),
        reported_result=(
            ScientificResult(
                outcome=result.outcome,
                value=result.value,
                unit=result.unit,
                direction=result.direction,
                result_text=result.result_text,
                baseline_value=result.baseline_value,
                target_value=result.target_value,
                result_kind=result.result_kind,
            )
            if result is not None
            else None
        ),
        attribution_scope=output.attribution_scope,
        scientific_context=_scientific_context(output.scientific_context),
        resolution_status=output.resolution_status,
        failure_reason=None,
        confidence=output.confidence,
        related_source_refs_explicit=bool(related_sources),
        origin="agent_authored",
        created_by_user_id=user_id,
        created_by_tool_call_id=tool_call_id,
        created_at=datetime.now(UTC),
    )


async def _parse_batch(
    batch: Mapping[str, Any],
    *,
    workspace_id: str,
    db,
) -> PaperExperimentModelOutput:
    document_id = str(batch.get("document_id") or "").strip()
    if not document_id:
        raise RequestInvalidException(
            data={"code": "research_stage_result_invalid"}
        )
    preparation = await DocumentRepo.read_preparation(workspace_id, document_id, db=db)
    if preparation.status != "ready" or preparation.preparation_fingerprint is None:
        raise ResourceConflictException(
            data={"code": "prepared_document_input_stale"}
        )
    experiments = batch.get("experiments")
    source_labels = batch.get("source_labels")
    if not isinstance(experiments, list) or not isinstance(source_labels, Mapping):
        raise RequestInvalidException(
            data={"code": "research_stage_result_invalid"}
        )
    return parse_paper_experiment_response(
        {
            "experiments": experiments,
            "source_labels": list(source_labels),
        },
        document_id=document_id,
        source_fingerprint=preparation.preparation_fingerprint,
        source_labels=source_labels,
    )


class ExperimentEvidenceService:
    def __init__(
        self,
        work_items: WorkItemRepository,
        paper_experiments: PaperExperimentRepository,
    ) -> None:
        self.work_items = work_items
        self.paper_experiments = paper_experiments

    async def accept_task_output(self, context, user_id: str) -> None:
        if context.action == "validate_evidence":
            await self.accept_evidence_output(context, user_id)
            return
        if context.work_item_id is None or context.work_item_revision is None:
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        batches = _draft_batches(context.checkpoint)
        async with database.AsyncSessionLocal() as db, db.begin():
            revisions = []
            for batch in batches:
                output = await _parse_batch(
                    batch,
                    workspace_id=context.workspace_id,
                    db=db,
                )
                keys = tuple(
                    str(item.payload.get("series_key") or "").strip()
                    for item in output.experiments
                )
                if not keys or any(not key for key in keys):
                    raise RequestInvalidException(
                        data={"code": "research_stage_result_invalid"}
                    )
                reconciled = reconcile_model_output(
                    output,
                    accepted_experiment_keys=keys,
                )
                document_id = output.document_id
                experiment_ids = tuple(
                    f"{document_id}:{key}"
                    for key in reconciled.accepted_experiment_keys
                )
                versions = []
                for experiment_id in experiment_ids:
                    latest = await self.paper_experiments.read_latest_revision(
                        db,
                        experiment_id,
                    )
                    versions.append(
                        latest.revision.experiment_version + 1
                        if latest is not None
                        else 1
                    )
                revisions.extend(
                    bind_model_output(
                        reconciled,
                        experiment_ids=experiment_ids,
                        experiment_versions=tuple(versions),
                        document_id=document_id,
                        source_fingerprint=output.source_fingerprint,
                    )
                )

            revision_ids = []
            for revision in revisions:
                stored = await self.paper_experiments.add_revision(
                    db,
                    revision,
                    created_by=user_id,
                )
                revision_ids.append(("paper_experiment", str(stored.revision_id)))

            next_stage = (
                "validating_evidence"
                if context.stage == "reconstructing_experiments"
                else "reconstructing_experiments"
            )
            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=tuple(revision_ids),
                next_stage=next_stage,
            )

    async def accept_evidence_output(self, context, user_id: str) -> None:
        if context.work_item_id is None or context.work_item_revision is None:
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        batches = _evidence_batches(context.checkpoint)
        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .where(WorkItemORM.work_item_id == context.work_item_id)
                .with_for_update()
            )
            if item is None or item.workspace_id != context.workspace_id:
                raise RequestInvalidException(
                    data={"code": "research_work_item_not_found"}
                )
            if item.revision != context.work_item_revision:
                raise ResourceConflictException(
                    data={"code": "research_revision_conflict"}
                )
            if item.current_stage != "validating_evidence":
                raise RequestInvalidException(
                    data={"code": "research_stage_invalid"}
                )
            if not item.objective_id:
                raise RequestInvalidException(
                    data={"code": "research_stage_result_invalid"}
                )

            preparation_rows = (
                await db.execute(
                    select(DocumentORM, DocumentPreparationORM)
                    .join(
                        DocumentPreparationORM,
                        DocumentPreparationORM.document_id == DocumentORM.document_id,
                    )
                    .where(
                        DocumentORM.workspace_id == item.workspace_id,
                        DocumentORM.document_id.in_(item.document_ids),
                    )
                )
            ).all()
            preparation_by_document = {
                document.document_id: preparation
                for document, preparation in preparation_rows
                if document.status == "ready"
            }
            if set(preparation_by_document) != set(item.document_ids) or any(
                preparation.source_fingerprint is None
                for preparation in preparation_by_document.values()
            ):
                raise ResourceConflictException(
                    data={"code": "prepared_document_input_stale"}
                )
            document_inputs = tuple(
                PreparedDocumentInput(
                    document_id=document_id,
                    preparation_fingerprint=preparation_by_document[
                        document_id
                    ].source_fingerprint,
                )
                for document_id in item.document_ids
            )

            source_reads = _source_reads(
                context.checkpoint,
                document_ids=tuple(item.document_ids),
            )

            version = await db.scalar(
                select(func.max(ObjectiveAnalysisORM.analysis_version)).where(
                    ObjectiveAnalysisORM.workspace_id == item.workspace_id,
                    ObjectiveAnalysisORM.objective_id == item.objective_id,
                )
            )
            analysis_version = int(version or 0) + 1
            records: list[ObjectiveEvidence] = []
            position = 0
            for output, labels in batches:
                resolved_sources = []
                for label, locator in labels.items():
                    source_kind = str(locator.get("source_kind") or "").strip()
                    source_ref = str(locator.get("source_ref") or "").strip()
                    candidates = []
                    for (document_id, kind, ref), source in source_reads.items():
                        if kind != source_kind or ref != source_ref:
                            continue
                        expected_version = preparation_by_document[
                            document_id
                        ].source_fingerprint
                        source_version = str(
                            source.get("source_version") or ""
                        ).strip()
                        if source_version and source_version != expected_version:
                            continue
                        candidates.append(
                            {**source, "workspace_id": item.workspace_id}
                        )
                    if len(candidates) != 1:
                        raise RequestInvalidException(
                            data={
                                "code": "research_evidence_source_invalid",
                                "source_label": label,
                            }
                        )
                    resolved_sources.append(candidates[0])
                if not resolved_sources:
                    raise RequestInvalidException(
                        data={"code": "research_evidence_source_invalid"}
                    )
                related_sources = tuple(
                    {
                        "source_kind": source["source_kind"],
                        "source_ref": source["source_ref"],
                    }
                    for source in resolved_sources[1:]
                )
                for extraction in output.extractions:
                    position += 1
                    records.append(
                        _evidence_record(
                            output=extraction,
                            source=resolved_sources[0],
                            objective_id=item.objective_id,
                            analysis_version=analysis_version,
                            user_id=user_id,
                            tool_call_id=context.task_id,
                            position=position,
                            related_sources=related_sources,
                        )
                    )
            if not records:
                await self.work_items.commit_task_revisions(
                    db,
                    work_item_id=item.work_item_id,
                    user_id=user_id,
                    task_id=context.task_id,
                    expected_revision=context.work_item_revision,
                    revision_ids=(),
                    next_stage="validating_evidence",
                    status="blocked",
                    blocked_reason="research_evidence_insufficient",
                )
                return

            _, evidence_ids = await ObjectiveRepo.publish_agent_evidence(
                db,
                workspace_id=item.workspace_id,
                objective_id=item.objective_id,
                document_inputs=document_inputs,
                evidence_records=tuple(records),
                user_id=user_id,
                tool_call_id=context.task_id,
            )
            await self.work_items.commit_task_revisions(
                db,
                work_item_id=item.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=tuple(
                    ("objective_evidence", evidence_id) for evidence_id in evidence_ids
                ),
                next_stage="comparing_results",
            )


__all__ = ["ExperimentEvidenceService"]
