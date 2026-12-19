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
from document.repositories.document_repository import DocumentRepo, DocumentNotFound
from document.repositories.source_repository import SourceRepo
from research.application.authoring.paper_experiment_authoring_service import (
    _source_payloads,
    _source_digest_map,
)
from research.application.results.source_bundle import build_source_catalog
from research.application.results.paper_experiment_contract import _collect_source_labels
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence import database
from research.repositories.work_item_repository import WorkItemRepository


def _draft_batches(checkpoint: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    raw = checkpoint.get("paper_experiment_drafts")
    if checkpoint.get("research_state", {}).get("proposal_version") is not None:
        raw = None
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
                    **{
                        key: data[key]
                        for key in (
                            "draft",
                            "source_version",
                            "source_fingerprint",
                            "read_digests",
                        )
                        if key in data
                    },
                }
        raw = list(by_document.values())
    if not isinstance(raw, list) or not raw:
        raise RequestInvalidException(data={"code": "research_stage_result_invalid"})
    batches = tuple(item for item in raw if isinstance(item, Mapping))
    if len(batches) != len(raw):
        raise RequestInvalidException(data={"code": "research_stage_result_invalid"})
    return batches


def scope_for(item, payload):
    excluded = set(payload.get("excluded_document_ids") or ())
    docs = [d for d in item.document_ids if d not in excluded]
    if not docs or len(set(docs)) != len(docs):
        raise RequestInvalidException(data={"code": "research_coverage_invalid"})
    snapshot = dict(
        objective_id=item.objective_id,
        question=payload.get("question", item.title),
        requested_comparator=payload.get("requested_comparator"),
    )
    for key in ("material_scope", "variables", "outcomes", "constraints"):
        snapshot[key] = list(payload.get(key) or ())
    return docs, snapshot


async def checked_sources(db, workspace_id, batch, *, for_update=True):
    doc = batch["document_id"]
    try:
        prep = await DocumentRepo.read_preparation(workspace_id, doc, db=db, for_update=for_update)
    except DocumentNotFound as exc:
        raise RequestInvalidException(data={"code": "research_document_not_found"}) from exc
    source = await SourceRepo.read_document_in_session(workspace_id, doc, db=db)
    fingerprint = prep.preparation_fingerprint
    if (
        prep.status != "ready"
        or not fingerprint
        or fingerprint != batch.get("source_fingerprint")
        or source is None
        or not batch.get("source_version")
        or source.metadata.get("source_fingerprint") != batch["source_version"]
    ):
        raise ResourceConflictException(
            "Source changed", data={"code": "prepared_document_input_stale"}
        )
    payloads = _source_payloads(source)
    catalog = build_source_catalog(
        document_id=doc, source_fingerprint=fingerprint, source_payloads=payloads
    )
    digests = _source_digest_map(payloads)
    if not isinstance(batch.get("draft"), Mapping) or not isinstance(
        batch.get("source_labels"), Mapping
    ):
        raise ValueError("missing draft or source catalog")
    labels = _collect_source_labels(batch["draft"])
    if not labels or labels != set(batch["read_digests"]):
        raise ValueError("missing read receipts")
    for label in labels:
        ref = catalog.get(label)
        if not ref or batch["source_labels"].get(label) != ref:
            raise ValueError("invalid source label")
        if digests[ref["source_kind"], ref["source_ref"]] != batch["read_digests"][label]:
            raise ResourceConflictException(
                "Changed text", data={"code": "prepared_document_input_stale"}
            )
    return {label: catalog[label] for label in sorted(labels)}


def screening_record(batch, refs):
    draft = batch["draft"]
    note = draft.get("screening_note")
    if (
        draft.get("experiments")
        or batch.get("experiments")
        or not isinstance(note, str)
        or not note.strip()
        or not draft.get("source_labels")
        or type(draft.get("screening_complete")) is not bool
    ):
        raise ValueError("invalid screening receipt")
    return {
        "note": note,
        "complete": draft["screening_complete"],
        "sources": {key: refs[key] for key in draft["source_labels"]},
    }


async def _parse_batch(
    batch: Mapping[str, Any],
    *,
    workspace_id: str,
    db,
) -> PaperExperimentModelOutput:
    document_id = str(batch.get("document_id") or "").strip()
    if not document_id:
        raise RequestInvalidException(data={"code": "research_stage_result_invalid"})
    refs = await checked_sources(db, workspace_id, batch)
    return parse_paper_experiment_response(
        batch["draft"],
        document_id=document_id,
        source_fingerprint=batch["source_fingerprint"],
        source_labels=refs,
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
        state = context.checkpoint.get("research_state") or {}
        async with database.AsyncSessionLocal() as db, db.begin():
            item = await self.work_items.lock_stage(db, context, user_id)
            payload = await self.work_items.lock_objective_scope(db, item)
            scope, snapshot = scope_for(item, payload)
            if (
                state.get("document_ids") != scope
                or state.get("objective_snapshot") != snapshot
            ):
                raise ResourceConflictException(
                    "Objective scope changed", data={"code": "research_revision_conflict"}
                )
            docs = [batch.get("document_id") for batch in batches]
            if (
                len(docs) != len(scope)
                or not all(doc in scope for doc in docs)
                or set(docs) != set(scope)
            ):
                raise RequestInvalidException(data={"code": "research_coverage_invalid"})
            prepared_outputs = []
            screened = False
            for batch in sorted(batches, key=lambda b: b["document_id"]):
                try:
                    if "proposal_version" not in state and "read_digests" not in batch:
                        from research.application.results.legacy_review import recover_reads

                        batch = recover_reads(batch, context.checkpoint)
                    output = await _parse_batch(
                        batch,
                        workspace_id=context.workspace_id,
                        db=db,
                    )
                    prepared = prepare_model_output(output)
                    if not prepared.output.experiments:
                        screening_record(batch, output.source_labels)
                        screened = True
                        continue
                    if batch["draft"].get("screening_note") is not None:
                        raise ValueError("mixed screening and experiments")
                except (ValueError, TypeError, KeyError) as exc:
                    raise RequestInvalidException(
                        data={"code": "research_stage_result_invalid"}
                    ) from exc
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
            revision_ids = tuple(
                ("paper_experiment", str(stored_revision.revision_id))
                for stored_revision in stored.revisions
            )

            if screened:
                revision_ids += (("screening_task", context.task_id),)
            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=revision_ids,
                next_stage="selecting_experiments",
                document_ids=tuple(scope),
            )


__all__ = ["PaperExperimentService"]
