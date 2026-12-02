"""Validate Agent Task experiment drafts and persist PaperExperiment revisions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from research.application.results.paper_experiment_contract import (
    PaperExperimentModelOutput,
    parse_paper_experiment_response,
    prepare_model_output,
)
from research.application.results.experiment_analysis_writer import (
    write_paper_experiment_revisions,
)
from document.repositories.document_repository import DocumentRepo
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence import database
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


class PaperExperimentService:
    def __init__(
        self,
        work_items: WorkItemRepository,
    ) -> None:
        self.work_items = work_items

    async def accept_task_output(self, context, user_id: str) -> None:
        if context.work_item_id is None or context.work_item_revision is None:
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        batches = _draft_batches(context.checkpoint)
        async with database.AsyncSessionLocal() as db, db.begin():
            prepared_outputs = []
            for batch in batches:
                output = await _parse_batch(
                    batch,
                    workspace_id=context.workspace_id,
                    db=db,
                )
                try:
                    prepared = prepare_model_output(output)
                except ValueError as exc:
                    raise RequestInvalidException(
                        data={"code": "research_stage_result_invalid"}
                    ) from exc
                if not prepared.output.experiments:
                    raise RequestInvalidException(
                        data={"code": "research_stage_result_invalid"}
                    )
                prepared_outputs.append(prepared)

            try:
                stored = await write_paper_experiment_revisions(
                    experiment_outputs=tuple(prepared_outputs),
                    db=db,
                    created_by=user_id,
                )
            except ValueError as exc:
                raise RequestInvalidException(
                    data={"code": "research_stage_result_invalid"}
                ) from exc
            document_ids = tuple(
                dict.fromkeys(batch["document_id"] for batch in batches)
            )
            revision_ids = tuple(
                ("paper_experiment", str(item.revision_id))
                for item in stored.revisions
            )

            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=tuple(revision_ids),
                next_stage="selecting_experiments",
                document_ids=document_ids,
            )


__all__ = ["PaperExperimentService"]
