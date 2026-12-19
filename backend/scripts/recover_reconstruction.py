"""Audit missing v1 reconstruction scope and paper-local references before retry.

Run against a restored, offline database. Default inspection never edits rows.
The operator reviews the exact proposed change and supplies its digest to apply.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import sys

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core.domain.models import digest_arguments  # noqa: E402
from exceptions import RequestInvalidException, ResourceConflictException  # noqa: E402
from infra.persistence import database  # noqa: E402
from infra.persistence.postgres.models.chat import AgentOperationORM, AgentTaskORM  # noqa: E402
from infra.persistence.postgres.models.objective import (  # noqa: E402
    ObjectiveAnalysisORM, ObjectiveExperimentSelectionORM, ObjectiveResearchORM,
)
from infra.persistence.postgres.models.paper_experiment import PaperExperimentORM  # noqa: E402
from infra.persistence.postgres.models.work_item import (  # noqa: E402
    ResearchWorkItemRevisionORM, ResearchWorkItemTaskORM, WorkItemORM,
)
from research.agent.capabilities.paper_experiment_authoring import PaperExperimentDraftToolRequest  # noqa: E402
from research.application.authoring.paper_experiment_authoring_service import _canonical_digest  # noqa: E402
from research.application.paper_experiment_service import checked_sources, scope_for  # noqa: E402
from research.application.results.evidence_review import check_links, review_inputs  # noqa: E402
from research.application.results.legacy_review import recover_reads  # noqa: E402
from research.discovery.domain.objective import build_research_objective_id  # noqa: E402
from research.domain.paper_experiment import SourceReference  # noqa: E402
from research.repositories.paper_experiment_repository import PaperExperimentRepository  # noqa: E402
from research.repositories.work_item_repository import WorkItemRepository  # noqa: E402


class RecoveryConflict(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise RecoveryConflict(reason)


def historical_scope(item, payload, parent, analysis, contexts, attempts):
    docs, snapshot = scope_for(item, payload)
    require(
        parent and parent.workspace_id == item.workspace_id and parent.kind == "workspace_analysis"
        and parent.document_ids == docs == item.document_ids and item.objective_id in parent.output_revision_ids
        and payload.get("workspace_id") == item.workspace_id and payload.get("objective_id") == item.objective_id
        and payload.get("origin") == "system_discovered" and not payload.get("parent_objective_id")
        and not payload.get("excluded_document_ids") and payload.get("requested_comparator") is None
        and not payload.get("mechanisms"),
        "ambiguous_parent_scope",
    )
    require(
        build_research_objective_id(**{k: v for k, v in snapshot.items() if k != "objective_id"},
                                    mechanisms=()) == item.objective_id,
        "objective_identity_changed",
    )
    matches = [context for context in contexts if context["objective_id"] == item.objective_id]
    require(len(matches) == 1 and all(matches[0][k] == snapshot[k] for k in (
        "question", "material_scope", "variables", "outcomes"
    )), "workspace_context_conflict")
    frozen = {k: snapshot[k] for k in ("objective_id", "question", "variables", "outcomes", "constraints")}
    frozen["analysis_version"] = analysis.analysis_version
    inputs = analysis.payload["document_inputs"]
    require(docs == [entry["document_id"] for entry in inputs], "analysis_input_conflict")
    for state in attempts:
        require(state.get("stage") == "selecting_experiments" and "proposal_version" not in state
                and "document_inputs" not in state and state.get("objective_snapshot") == frozen
                and state["paper_experiment_revisions"] == attempts[0]["paper_experiment_revisions"],
                "screening_snapshot_conflict")
    return {"document_ids": docs, "objective_snapshot": snapshot}


async def checked_operations(db, task, *, lock):
    operations = task.checkpoint["operations"]
    query = select(AgentOperationORM).where(AgentOperationORM.task_id == task.task_id)
    stored = {row.operation_id: row for row in await db.scalars(query.with_for_update() if lock else query)}
    require(operations and len(stored) == len(operations)
            and set(stored) == {op["operation_id"] for op in operations}, "operation_set_conflict")
    previous = None
    for op in operations:
        record = stored[op["operation_id"]]
        require(record.status in {"succeeded", "failed"} and record.status == op["status"]
                and record.name == op["name"] and record.arguments == op["arguments"]
                and record.arguments_digest == op["arguments_digest"] == digest_arguments(record.arguments)
                and op["task_id"] == task.task_id and record.tool_call_id == op.get("tool_call_id")
                and record.result == op.get("result") and (record.result or {}).get("status") == record.status,
                "operation_conflict")
        require(previous is None or previous < record.created_at, "operation_order_conflict")
        previous = record.created_at
    return operations


async def restore_reconstruction(db, *, workspace_id, work_item_id, screening_task_id, apply_digest=None):
    lock = apply_digest is not None
    async with db.begin():
        if not lock:
            await db.connection(execution_options={
                "isolation_level": "REPEATABLE READ", "postgresql_readonly": True,
            })
        item = await db.get(WorkItemORM, work_item_id, with_for_update=lock)
        require(item and item.workspace_id == workspace_id and item.kind == "objective_research"
                and item.current_stage == "selecting_experiments" and item.status == "active"
                and item.revision == 1 and item.blocked_reason == "research_selection_reference_invalid"
                and not item.requires_user_confirmation
                and item.parent_work_item_id and item.objective_id, "work_item_changed")
        repo = WorkItemRepository()
        require(await repo.current_stage_task(db, work_item_id) == (screening_task_id, "completed"),
                "screening_attempt_changed")
        objective = await db.get(ObjectiveResearchORM, (workspace_id, item.objective_id), with_for_update=lock)
        require(objective and objective.origin == "system_discovered", "objective_missing")
        payload = objective.payload
        version = payload.get("active_analysis_version")
        require(type(version) is int and version == 1 and payload.get("published_analysis_version") is None,
                "unexpected_publication")
        analyses = select(ObjectiveAnalysisORM).where(
            ObjectiveAnalysisORM.workspace_id == workspace_id, ObjectiveAnalysisORM.objective_id == item.objective_id
        )
        rows = (await db.scalars(analyses.with_for_update() if lock else analyses)).all()
        require(len(rows) == 1, "unexpected_analysis_count")
        analysis = rows[0]
        require(analysis.analysis_version == version == analysis.payload.get("analysis_version")
                and analysis.payload.get("objective_id") == item.objective_id
                and analysis.payload.get("workspace_id") == workspace_id
                and analysis.status == analysis.payload.get("status") == "running"
                and analysis.payload.get("phase") == "selection_ready"
                and analysis.payload.get("work_item_id") == work_item_id
                and analysis.payload.get("analysis_contract_version") == "research-work-item.v1"
                and not analysis.payload.get("selection_task_id") and not analysis.payload.get("finding_task_id"),
                "unexpected_analysis")
        parent = await db.get(WorkItemORM, item.parent_work_item_id, with_for_update=lock)
        link = ResearchWorkItemTaskORM
        query = (select(AgentTaskORM, link).join(link, link.task_id == AgentTaskORM.task_id)
                 .where(link.work_item_id == work_item_id).order_by(link.created_at, link.task_id))
        tasks = (await db.execute(query.with_for_update() if lock else query)).all()
        require(len(tasks) >= 2 and all(t.status == "completed" and t.work_item_id == work_item_id
                and t.work_item_revision == l.work_item_revision for t, l in tasks), "unsettled_task")
        reconstruction, first = tasks[0]
        require(first.action == "reconstruct_experiments" and first.work_item_revision == 0
                and first.stage in {"defining_scope", "reconstructing_experiments"}
                and all(l.stage == "selecting_experiments" and l.action == "select_objective_experiments"
                        and l.work_item_revision == 1 for _, l in tasks[1:]), "task_lineage_conflict")
        checkpoint = reconstruction.checkpoint
        require("paper_experiment_drafts" not in checkpoint, "ambiguous_draft_storage")
        operations = await checked_operations(db, reconstruction, lock=lock)
        for attempt, _ in tasks[1:]:
            await checked_operations(db, attempt, lock=lock)
        require(operations[0]["name"] == "get_workspace_context" and operations[0]["status"] == "succeeded"
                and operations[0]["result"]["data"]["workspace"]["workspace_id"] == workspace_id,
                "missing_workspace_context")
        contexts = operations[0]["result"]["data"]["objectives"]
        attempts = [t.checkpoint["research_state"] for t, _ in tasks[1:]]
        state = historical_scope(item, payload, parent, analysis, contexts, attempts)
        require("research_state" not in checkpoint or checkpoint["research_state"] == state,
                "existing_scope_conflict")
        inputs = {i["document_id"]: i["preparation_fingerprint"] for i in analysis.payload["document_inputs"]}
        ids = await repo.reconstruction_outputs(db, work_item_id, "paper_experiment")
        frozen = attempts[0]["paper_experiment_revisions"]
        require(len(frozen) == len(inputs) == len(ids) and len(set(ids)) == len(ids)
                and sorted(item.output_revision_ids) == sorted(ids)
                and not await repo.reconstruction_outputs(db, work_item_id, "screening_task"), "revision_count_conflict")
        lineage = ResearchWorkItemRevisionORM
        require(await db.scalar(select(lineage.work_item_id).where(
            lineage.revision_kind == "paper_experiment", lineage.revision_id.in_(ids),
            lineage.work_item_id != work_item_id).limit(1)) is None, "shared_experiment_revision")
        selection = ObjectiveExperimentSelectionORM
        require(await db.scalar(select(selection.id).where(selection.revision_id.in_(list(map(int, ids)))).limit(1)) is None,
                "experiment_already_selected")
        drafts = [op for op in operations if op["name"] == "propose_paper_experiment_draft" and op["status"] == "succeeded"]
        require(len(drafts) == len(ids), "ambiguous_draft_count")
        paper_repo = PaperExperimentRepository()
        planned, reviewed, revisions, changes = [], {}, {}, []
        for index, (identity, entry) in enumerate(zip(ids, frozen, strict=True), 1):
            revision_id = int(identity)
            require(entry["revision_id"] == revision_id and entry["experiment_key"] == f"experiment-{index}",
                    "revision_identity_conflict")
            row = await db.get(PaperExperimentORM, revision_id, with_for_update=lock)
            require(row and row.archived_at is None and row.document_id in inputs and row.document_id not in reviewed
                    and row.experiment_id == entry["experiment_id"] and row.experiment_version == entry["experiment_version"]
                    and row.source_fingerprint == inputs[row.document_id], "paper_identity_conflict")
            doc = row.document_id
            revision = (await paper_repo.read_revision_by_id(db, revision_id)).revision
            current = json.loads(json.dumps(asdict(revision), default=str))
            require(dict(current, source_refs=[]) == entry["revision"], "frozen_experiment_changed")
            candidates = [op for op in drafts if op["result"]["data"]["document_id"] == doc]
            require(len(candidates) == 1, "ambiguous_document_draft")
            operation = candidates[0]
            data, arguments = operation["result"]["data"], operation["arguments"]
            marker = data.get("objective_id")
            require(marker is None or (marker in parent.output_revision_ids
                    and sum(c["objective_id"] == marker for c in contexts) == 1), "unverified_draft_context")
            require(data["source_fingerprint"] == inputs[doc] and arguments["document_id"] == doc
                    and arguments.get("objective_id") == marker
                    and data["experiment_count"] == len(data["experiments"]) == len(data["draft"]["experiments"]) == 1
                    and "read_digests" not in data and "source_version" not in data
                    and PaperExperimentDraftToolRequest.model_validate(arguments).raw_draft() == data["draft"],
                    "draft_identity_conflict")
            require(_canonical_digest(dict(workspace_id=workspace_id, document_id=doc, source_fingerprint=inputs[doc],
                    source_catalog=data["source_labels"], draft=data["draft"])) == data["draft_digest"], "draft_digest_conflict")
            experiment = data["draft"]["experiments"][0]
            labels = experiment["source_labels"]
            require(labels and len(labels) == len(set(labels)) and arguments["experiments"][0]["source_labels"] == labels
                    and experiment["label"] == row.label and experiment["scope_description"] == row.scope_description,
                    "experiment_source_conflict")
            recovered = recover_reads(data, checkpoint)
            verified = await checked_sources(db, workspace_id, recovered, for_update=lock)
            refs = [verified[label] for label in labels]
            require(row.source_refs_json in ([], refs), "existing_reference_conflict")
            if not row.source_refs_json:
                changes.append((row, refs))
            reviewed[doc] = dict(screening=None, preparation_fingerprint=inputs[doc], sources=verified)
            revisions[entry["experiment_key"]] = replace(revision, source_refs=tuple(SourceReference(**ref) for ref in refs))
            planned.append(dict(revision_id=revision_id, document_id=doc, draft_objective_id=marker,
                                different_draft_objective=marker is not None and marker != item.objective_id,
                                draft_digest=data["draft_digest"], source_version=recovered["source_version"],
                                read_labels=len(verified), experiment_refs=len(refs), refs_digest=_canonical_digest({"refs": refs})))
        check_links(reviewed, revisions)
        report = dict(workspace_id=workspace_id, objective_id=item.objective_id, work_item_id=work_item_id,
                      analysis_version=version, reconstruction_task_id=reconstruction.task_id,
                      screening_task_id=screening_task_id, scope_digest=_canonical_digest(state),
                      input_digest=_canonical_digest(analysis.payload), papers=planned,
                      parent_work_item_id=parent.work_item_id,
                      reconstruction_digest=_canonical_digest({k: v for k, v in checkpoint.items() if k != "research_state"}),
                      operations_digest=_canonical_digest({"operations": operations}),
                      attempts_digest=_canonical_digest({"attempts": [(t.task_id, t.checkpoint) for t, _ in tasks[1:]]}))
        digest = _canonical_digest(report)
        missing_state = "research_state" not in checkpoint
        require((missing_state and len(changes) == len(ids)) or (not missing_state and not changes),
                "partial_recovery_requires_review")
        report.update(review_digest=digest, missing_scope=missing_state, missing_references=len(changes), applied=False)
        if apply_digest is not None:
            require(apply_digest == digest, "review_digest_changed")
            if missing_state:
                reconstruction.checkpoint = dict(checkpoint, research_state=state)
            for row, refs in changes:
                row.source_refs_json = refs
            await db.flush()
            await review_inputs(db, item, payload, item.revision)
            report["applied"] = True
    return report


async def main(args):
    engine = database.build_database_engine(database.DatabaseSettings())
    database.AsyncSessionLocal.configure(bind=engine)
    try:
        async with database.AsyncSessionLocal() as db:
            try:
                result = await restore_reconstruction(db, workspace_id=args.workspace_id, work_item_id=args.work_item_id,
                                                       screening_task_id=args.screening_task_id, apply_digest=args.apply_digest)
            except RecoveryConflict as exc:
                result = {"blocked": str(exc)}
            except (RequestInvalidException, ResourceConflictException) as exc:
                result = {"blocked": (exc.data or {}).get("code", "invalid_provenance")}
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                result = {"blocked": "invalid_historical_shape"}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if "blocked" in result else 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--work-item-id", required=True)
    parser.add_argument("--screening-task-id", required=True)
    parser.add_argument("--apply-digest", help="Reviewed dry-run digest authorizing exactly this repair")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
