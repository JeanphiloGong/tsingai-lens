"""Validate Agent Task experiment drafts and publish Research revisions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from application.core.objectives.analysis.paper_experiment_contract import (
    PaperExperimentModelOutput,
    bind_model_output,
    parse_paper_experiment_response,
    reconcile_model_output,
)
from document.repositories.document_repository import DocumentRepo
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence import database
from repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.work_item_repository import WorkItemRepository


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


__all__ = ["ExperimentEvidenceService"]
