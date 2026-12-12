"""Research-owned orchestration around direct Agent Task execution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
from uuid import uuid4

from agent_core.runtime.task_execution import AgentTaskExecution
from agent_core.repositories.agent_task_repository import (
    AgentTaskRepository,
    TaskExecutionContext,
)
from exceptions import RequestInvalidException, ResourceConflictException, ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveExperimentSelectionORM,
    ObjectiveResearchORM,
)
from infra.persistence.postgres.models.workspace import DocumentPreparationORM
from infra.persistence.postgres.models.work_item import ResearchWorkItemRevisionORM
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.objective_experiment_selection_repository import (
    load_experiment_selection,
)
from infra.persistence.postgres.models.workspace import WorkspaceORM
from sqlalchemy import select


AcceptTaskOutput = Callable[[TaskExecutionContext, str], Awaitable[None]]


def _jsonable(value):
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


async def _selection_task_state(db, item: WorkItemORM) -> tuple[dict, dict]:
    if item.objective_id is None:
        raise RequestInvalidException(
            data={"code": "research_selection_proposal_invalid"}
        )
    objective_row = await db.get(
        ObjectiveResearchORM,
        (item.workspace_id, item.objective_id),
        with_for_update=True,
    )
    if objective_row is None:
        raise ResourceNotFoundException(data={"code": "objective_not_found"})
    payload = objective_row.payload or {}
    now = datetime.now(UTC)
    document_inputs = []
    for document_id in item.document_ids:
        preparation = await db.get(DocumentPreparationORM, document_id)
        if preparation is None or preparation.source_fingerprint is None:
            raise ResourceConflictException(
                "research document preparation is incomplete",
                data={"code": "prepared_document_input_stale"},
            )
        document_inputs.append(
            {
                "document_id": document_id,
                "preparation_fingerprint": (
                    preparation.preparation_fingerprint
                    or (preparation.profile_json or {}).get("profile_fingerprint")
                    or preparation.source_fingerprint
                ),
            }
        )
    latest = await db.scalar(
        select(ObjectiveAnalysisORM)
        .where(ObjectiveAnalysisORM.workspace_id == item.workspace_id,
               ObjectiveAnalysisORM.objective_id == item.objective_id)
        .order_by(ObjectiveAnalysisORM.analysis_version.desc())
        .limit(1)
    )
    if (latest is not None and latest.status == "running"
            and latest.payload.get("work_item_id") == item.work_item_id
            and latest.payload.get("document_inputs") == document_inputs
            and latest.analysis_version == payload.get("active_analysis_version")):
        analysis_version = latest.analysis_version
    else:
        analysis_version = max(latest.analysis_version if latest else 0,
                               payload.get("active_analysis_version") or 0) + 1
        analysis_payload = {
            "workspace_id": item.workspace_id,
            "objective_id": item.objective_id,
            "analysis_version": analysis_version,
            "document_inputs": document_inputs,
            "analysis_contract_version": "research-work-item.v1",
            "model_name": None,
            "prompt_versions": {},
            "stats": {},
            "status": "running",
            "phase": "selection_ready",
            "work_item_id": item.work_item_id,
            "processed_document_count": len(document_inputs),
            "total_document_count": len(document_inputs),
            "created_at": now.isoformat(),
            "completed_at": None,
            "origin": "system_generated",
            "scientific_record_source": "experiment_graph",
        }
        analysis = ObjectiveAnalysisORM(
            workspace_id=item.workspace_id,
            objective_id=item.objective_id,
            analysis_version=analysis_version,
            status="running",
            payload=analysis_payload,
            created_at=now,
            updated_at=now,
        )
        db.add(analysis)
        payload = {**payload, "active_analysis_version": analysis_version}
        objective_row.payload = payload
        objective_row.updated_at = now

    links = tuple(
        await db.scalars(
            select(ResearchWorkItemRevisionORM)
            .where(
                ResearchWorkItemRevisionORM.work_item_id == item.work_item_id,
                ResearchWorkItemRevisionORM.revision_kind == "paper_experiment",
                ResearchWorkItemRevisionORM.role == "output",
            )
            .order_by(
                ResearchWorkItemRevisionORM.created_at,
                ResearchWorkItemRevisionORM.revision_id,
            )
        )
    )
    if not links:
        raise RequestInvalidException(
            data={"code": "research_selection_experiment_unknown"}
        )
    paper_experiments = PaperExperimentRepository()
    revision_state: list[dict] = []
    model_experiments: list[dict] = []
    source_ledger: list[dict] = []
    for index, link in enumerate(links, start=1):
        try:
            revision_id = int(link.revision_id)
        except (TypeError, ValueError) as exc:
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            ) from exc
        stored = await paper_experiments.read_revision_by_id(db, revision_id)
        if stored is None:
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            )
        experiment_key = f"experiment-{index}"
        revision = _jsonable(asdict(stored.revision))
        revision_state.append(
            {
                "experiment_key": experiment_key,
                "revision_id": revision_id,
                "experiment_id": stored.revision.experiment_id,
                "experiment_version": stored.revision.experiment_version,
                "revision": revision,
            }
        )
        model_experiments.append(
            {
                "experiment_key": experiment_key,
                "label": stored.revision.label,
                "scope_description": stored.revision.scope_description,
                "binding_status": stored.revision.binding_status,
                "variants": revision["variants"],
                "test_conditions": revision["test_conditions"],
                "measurements": revision["measurements"],
                "comparisons": revision["comparisons"],
                "reported_interpretations": revision["reported_interpretations"],
                "unresolved_issues": revision["unresolved_issues"],
            }
        )
        for source in stored.revision.source_refs:
            source_ledger.append(
                {
                    "document_id": source.document_id,
                    "source_ref": source.source_ref,
                    "source_kind": source.source_kind,
                    "content_digest": source.source_fingerprint,
                    "status": "read",
                }
            )

    objective_snapshot = {
        "objective_id": item.objective_id,
        "analysis_version": analysis_version,
        "question": payload.get("question", ""),
        "variables": list(payload.get("variables", ())),
        "outcomes": list(payload.get("outcomes", ())),
        "constraints": list(payload.get("constraints", ())),
    }
    state = {
        "stage": "selecting_experiments",
        "objective_snapshot": objective_snapshot,
        "source_ledger": source_ledger,
        "paper_experiment_revisions": revision_state,
        "selection_proposals": [],
        "current_step": "select_experiments",
        "next_actions": ["Submit the complete selection proposal"],
    }
    model_state = {
        "objective_snapshot": objective_snapshot,
        "experiments": model_experiments,
        "instructions": (
            "Use only the experiment_key, measurement_key and comparison_key values "
            "shown in this state. Submit a complete selections array."
        ),
    }
    return state, model_state


async def _experiment_task_state(db, item: WorkItemORM) -> dict:
    if item.objective_id is None:
        raise ResourceNotFoundException(data={"code": "objective_not_found"})
    objective_row = await db.get(
        ObjectiveResearchORM,
        (item.workspace_id, item.objective_id),
        with_for_update=True,
    )
    if objective_row is None:
        raise ResourceNotFoundException(data={"code": "objective_not_found"})
    payload = objective_row.payload or {}
    excluded_document_ids = set(payload.get("excluded_document_ids") or ())
    document_ids = [
        document_id
        for document_id in item.document_ids
        if document_id not in excluded_document_ids
    ]
    seed_document_ids = [
        document_id
        for document_id in payload.get("seed_document_ids") or ()
        if document_id in document_ids
    ]
    reading_sources = [
        source
        for source in payload.get("reading_sources") or ()
        if isinstance(source, dict)
        and source.get("document_id") in document_ids
    ]
    return {
        "stage": item.current_stage,
        "objective_snapshot": {
            "objective_id": item.objective_id,
            "question": payload.get("question", item.title),
            "material_scope": list(payload.get("material_scope") or ()),
            "variables": list(payload.get("variables") or ()),
            "outcomes": list(payload.get("outcomes") or ()),
            "constraints": list(payload.get("constraints") or ()),
            "requested_comparator": payload.get("requested_comparator"),
        },
        "document_ids": document_ids,
        "seed_document_ids": seed_document_ids,
        "reading_sources": reading_sources,
        "current_step": "read_seed_sources",
        "next_actions": [
            "Read the seed paper Sources before opening other intake documents.",
            "Submit a complete PaperExperiment draft for each relevant paper.",
        ],
    }


async def _finding_task_state(db, item: WorkItemORM) -> tuple[dict, dict]:
    if item.objective_id is None:
        raise RequestInvalidException(
            data={"code": "research_finding_proposal_invalid"}
        )
    objective_row = await db.get(
        ObjectiveResearchORM,
        (item.workspace_id, item.objective_id),
    )
    if objective_row is None:
        raise ResourceNotFoundException(data={"code": "objective_not_found"})
    payload = objective_row.payload or {}
    analysis_version = payload.get("active_analysis_version")
    if type(analysis_version) is not int or analysis_version < 1:
        analysis_version = payload.get("published_analysis_version")
    if type(analysis_version) is not int or analysis_version < 1:
        raise ResourceConflictException(
            "research Objective has no active analysis snapshot",
            data={"code": "research_revision_conflict"},
        )
    analysis = await db.get(
        ObjectiveAnalysisORM,
        (item.workspace_id, item.objective_id, analysis_version),
    )
    if analysis is None or analysis.status not in {"running", "succeeded"}:
        raise ResourceConflictException(
            "research Objective analysis is not completed",
            data={"code": "research_revision_conflict"},
        )

    selection_ids = tuple(
        await db.scalars(
            select(ResearchWorkItemRevisionORM.revision_id)
            .where(
                ResearchWorkItemRevisionORM.work_item_id == item.work_item_id,
                ResearchWorkItemRevisionORM.stage == "selecting_experiments",
                ResearchWorkItemRevisionORM.revision_kind
                == "objective_experiment_selection",
                ResearchWorkItemRevisionORM.role == "output",
            )
            .order_by(
                ResearchWorkItemRevisionORM.created_at,
                ResearchWorkItemRevisionORM.revision_id,
            )
        )
    )
    if not selection_ids:
        raise RequestInvalidException(
            data={"code": "research_finding_selection_unknown"}
        )

    rows = tuple(
        await db.scalars(
            select(ObjectiveExperimentSelectionORM)
            .where(
                ObjectiveExperimentSelectionORM.workspace_id == item.workspace_id,
                ObjectiveExperimentSelectionORM.objective_id == item.objective_id,
                ObjectiveExperimentSelectionORM.analysis_version == analysis_version,
                ObjectiveExperimentSelectionORM.selection_id.in_(selection_ids),
            )
            .order_by(ObjectiveExperimentSelectionORM.selection_id)
        )
    )
    if len(rows) != len(selection_ids):
        raise RequestInvalidException(
            data={"code": "research_finding_selection_unknown"}
        )

    paper_experiments = PaperExperimentRepository()
    references: list[dict] = []
    model_selections: list[dict] = []
    for index, row in enumerate(rows, start=1):
        selection = await load_experiment_selection(db, row)
        stored = await paper_experiments.read_revision_by_id(db, row.revision_id)
        if stored is None:
            raise RequestInvalidException(
                data={"code": "research_finding_selection_unknown"}
            )
        comparisons_by_key = {
            comparison.comparison_key: comparison
            for comparison in stored.revision.comparisons
        }
        comparisons = []
        for comparison_key in selection.comparison_keys:
            comparison = comparisons_by_key.get(comparison_key)
            if comparison is None:
                raise RequestInvalidException(
                    data={"code": "research_finding_selection_unknown"}
                )
            comparisons.append(_jsonable(asdict(comparison)))
        selection_key = f"selection-{index}"
        references.append(
            {
                "selection_key": selection_key,
                "selection_id": selection.selection_id,
            }
        )
        model_selections.append(
            {
                "selection_key": selection_key,
                "outcome": selection.outcome,
                "measurement_keys": list(selection.measurement_keys),
                "comparison_keys": list(selection.comparison_keys),
                "comparisons": comparisons,
                "missing_context": list(selection.missing_context),
                "limitations": list(selection.limitations),
            }
        )
    state = {
        "stage": "synthesizing_findings",
        "objective_snapshot": {
            "objective_id": item.objective_id,
            "analysis_version": analysis_version,
            "question": payload.get("question", ""),
            "variables": list(payload.get("variables", ())),
            "outcomes": list(payload.get("outcomes", ())),
        },
        "finding_selection_refs": references,
        "finding_proposals": [],
        "current_step": "synthesize_findings",
        "next_actions": ["Submit one complete synthesis for each Finding dimension"],
    }
    model_state = {
        "objective": state["objective_snapshot"],
        "selections": model_selections,
        "instructions": (
            "Group only selections that describe the same changed variables and outcome. "
            "Derive factors, outcome and direction from the comparisons. Submit one "
            "complete synthesis entry for each Finding dimension."
        ),
    }
    return state, model_state


@dataclass(frozen=True)
class ResearchTaskExecution:
    """Run an Agent Task and hand completed output to Research validation."""

    agent_execution: AgentTaskExecution
    agent_tasks: AgentTaskRepository
    accept_task_output: AcceptTaskOutput

    async def create_task(
        self,
        *,
        work_item_id: str,
        user_id: str,
        expected_revision: int,
    ) -> str:
        """Create the Agent Task for the Work Item's current stage."""

        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM, WorkspaceORM.workspace_id == WorkItemORM.workspace_id)
                .where(
                    WorkItemORM.work_item_id == work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if item is None:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            if item.revision != expected_revision:
                raise ResourceConflictException(
                    "research Work Item revision is stale",
                    data={"code": "research_revision_conflict"}
                )
            actions = {
                "defining_scope": "reconstruct_experiments",
                "reconstructing_experiments": "reconstruct_experiments",
                "selecting_experiments": "select_objective_experiments",
                "synthesizing_findings": "synthesize_findings",
            }
            action = actions.get(item.current_stage)
            if action is None:
                raise RequestInvalidException(
                    data={"code": "research_stage_invalid"}
                )
            task_id = f"task_{uuid4().hex}"
            initial_checkpoint = None
            if action == "select_objective_experiments":
                research_state, model_state = await _selection_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Select the PaperExperiment measurements and comparisons that "
                    "answer the current Objective. Read the complete state below, "
                    "then call propose_objective_selection with local keys, a "
                    "reason, missing context and limitations. Submit a complete "
                    "selections array and do not submit formal IDs.\n\n"
                    + json.dumps(model_state, ensure_ascii=False)
                )
            elif action == "synthesize_findings":
                research_state, model_state = await _finding_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Synthesize one Finding for each selected experiment dimension. "
                    "Use only selection_key values from the state below. Derive "
                    "factors, outcome and direction from the comparisons. Call "
                    "propose_finding_synthesis with a statement, attribution scope, "
                    "synthesis status, certainty and limitations. Do not submit "
                    "formal IDs.\n\n"
                    + json.dumps(model_state, ensure_ascii=False)
                )
            else:
                research_state = await _experiment_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Reconstruct the paper-local experiments that address the question below. "
                    "Start with the seed papers and their reading_sources as leads. Inspect the "
                    "original Methods, Results, tables or captions needed to link each sample "
                    "and its conditions to the reported outcome, value and unit. Use another "
                    "paper in document_ids only for a specific open question. Use completed "
                    "reads and drafts in the Task history as you continue. "
                    "Call propose_paper_experiment_draft for each relevant paper with the "
                    "source-grounded observations and unresolved conditions. Finish when the "
                    "supported observations have been submitted and remaining gaps identified. "
                    "Research saves the accepted revisions on completion.\n\n"
                    + json.dumps(research_state, ensure_ascii=False)
                )
            await self.agent_tasks.insert_research_task(
                db,
                task_id=task_id,
                work_item_id=work_item_id,
                work_item_revision=expected_revision,
                stage=item.current_stage,
                action=action,
                user_id=user_id,
                initial_message={
                    "message_id": f"msg_{uuid4().hex}",
                    "created_at": datetime.now(UTC).isoformat(),
                    "role": "user",
                    "content": content,
                    "source_contexts": [],
                },
                initial_checkpoint=initial_checkpoint,
            )
            return task_id

    async def execute(self, *, task_id: str, user_id: str) -> str:
        status = await self.agent_execution.run_task(
            task_id=task_id,
            user_id=user_id,
        )
        if status != "completed":
            return status
        context = await self.agent_tasks.load_for_execution(
            task_id=task_id,
            user_id=user_id,
        )
        await self.accept_task_output(context, user_id)
        return status


__all__ = ["AcceptTaskOutput", "ResearchTaskExecution"]
