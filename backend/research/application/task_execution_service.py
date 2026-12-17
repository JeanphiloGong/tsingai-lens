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
    TaskBusyError,
    TaskExecutionContext,
)
from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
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
from research.repositories.work_item_repository import (
    OBJECTIVE_STAGE_ACTIONS,
    WorkItemRepository,
)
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
        .where(
            ObjectiveAnalysisORM.workspace_id == item.workspace_id,
            ObjectiveAnalysisORM.objective_id == item.objective_id,
        )
        .order_by(ObjectiveAnalysisORM.analysis_version.desc())
        .limit(1)
    )
    if (
        latest is not None
        and latest.status == "running"
        and latest.payload.get("work_item_id") == item.work_item_id
        and latest.payload.get("document_inputs") == document_inputs
        and latest.analysis_version == payload.get("active_analysis_version")
    ):
        analysis_version = latest.analysis_version
    else:
        analysis_version = (
            max(
                latest.analysis_version if latest else 0,
                payload.get("active_analysis_version") or 0,
            )
            + 1
        )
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
        if isinstance(source, dict) and source.get("document_id") in document_ids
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

    async def validate_output(
        self, context: TaskExecutionContext, user_id: str
    ) -> None:
        try:
            await self.accept_task_output(context, user_id)
        except RequestInvalidException as exc:
            # The Agent finished, but the proposal did not pass Research validation.
            # Keep that distinction visible after a stream disconnect or page reload.
            reason = (exc.data or {}).get("code", "research_stage_result_invalid")
            await WorkItemRepository.record_rejected_output(
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                reason=reason,
            )
            raise

    async def _validate_saved_output(
        self,
        *,
        task_id: str,
        user_id: str,
        work_item_id: str,
        revision: int,
        action: str,
    ) -> None:
        # The original event stream may still be handing this draft to Research.
        try:
            async with self.agent_tasks.execution_lock(task_id):
                context = await self.agent_tasks.load_for_execution(
                    task_id=task_id, user_id=user_id
                )
                if (
                    context.work_item_id != work_item_id
                    or context.action != action
                    or context.work_item_revision != revision
                    or context.status != "completed"
                ):
                    raise ResourceConflictException(
                        "Invalid stage attempt",
                        data={"code": "research_revision_conflict"},
                    )
                await self.validate_output(context, user_id)
        except TaskBusyError as exc:
            raise ResourceConflictException(
                "Stage validation is running",
                data={"code": "research_revision_conflict"},
            ) from exc

    async def create_task(
        self,
        *,
        work_item_id: str,
        user_id: str,
        expected_revision: int,
        retry_task_id: str | None = None,
    ) -> tuple[str, str]:
        """Return the current attempt and its status after an explicit stage request."""

        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .join(
                    WorkspaceORM, WorkspaceORM.workspace_id == WorkItemORM.workspace_id
                )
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
                    data={"code": "research_revision_conflict"},
                )
            action = OBJECTIVE_STAGE_ACTIONS.get(item.current_stage)
            if (
                action is None
                or item.kind != "objective_research"
                or item.status != "active"
                or item.requires_user_confirmation
            ):
                raise RequestInvalidException(data={"code": "research_stage_invalid"})

            attempt = await WorkItemRepository.current_stage_task(db, work_item_id)
            task_id, status = attempt or (None, None)
            retryable = status in {"failed", "cancelled"} or (
                status == "completed" and bool(item.blocked_reason)
            )
            # A failed attempt leaves the scientific revision unchanged. Only a
            # retry naming that exact failed attempt may replace it.
            if retry_task_id != (task_id if retryable else None):
                raise ResourceConflictException(
                    "Stage attempt changed", data={"code": "research_revision_conflict"}
                )
            if attempt and not retryable:
                task_id, status = attempt
                if status in {"accepted", "running"}:
                    return attempt
                if status != "completed":
                    raise ResourceConflictException(
                        "The existing task needs attention",
                        data={"code": "research_stage_action_invalid"},
                    )
                # Validation acquires the Work Item lock in its own transaction.
                await db.commit()
                await self._validate_saved_output(
                    task_id=task_id,
                    user_id=user_id,
                    work_item_id=work_item_id,
                    revision=expected_revision,
                    action=action,
                )
                return attempt
            item.blocked_reason = None
            task_id = f"task_{uuid4().hex}"
            initial_checkpoint = None
            if action == "select_objective_experiments":
                research_state, model_state = await _selection_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Select the PaperExperiment measurements and comparisons that "
                    "answer the current Objective. Choose only measurements with direct "
                    "binding and ready comparisons with direct or derived relations. Include "
                    "the matching measurements on both sides of each chosen comparison. "
                    "Use the local keys in the supplied state. Explain any evidence gaps "
                    "and limitations. If nothing qualifies, report the gap. Otherwise call "
                    "propose_objective_selection with the complete selections array.\n\n"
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
                    "formal IDs.\n\n" + json.dumps(model_state, ensure_ascii=False)
                )
            else:
                research_state = await _experiment_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Reconstruct the paper-local experiments that address objective_snapshot. "
                    "Use the seed papers and reading_sources as leads. Consult another paper "
                    "in document_ids only for a specific open question. Reuse completed reads.\n"
                    "1. Read the relevant Methods, Results, tables and captions. Link each "
                    "reported value and unit to its sample and test using separate "
                    "variant_binding_source_labels and test_binding_source_labels.\n"
                    "2. Judge protocol_specificity independently of protocol_completeness. "
                    "When a caption connects a result to a concrete method in Methods, "
                    "identify that method and cite both sources. For example, section thickness "
                    "measured by optical microscopy of etched cross sections can have exact "
                    "method identity even if magnification is missing. Record partial completeness "
                    "and missing_parameters. A generic microscopy heading or two possible "
                    "methods with no link to this result leave the method unresolved.\n"
                    "3. For each supported within-paper contrast, pair baseline and target "
                    "measurements of the same outcome under comparable tests, record all "
                    "changed variables and cite the sources linking both sides. Preserve "
                    "ambiguous measurements as observations with their limitations.\n"
                    "4. Call propose_paper_experiment_draft for each relevant paper. "
                    "Resolve any missing source reads before resubmitting. Research saves "
                    "the accepted revisions on completion.\n\n"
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
            return task_id, "accepted"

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
        await self.validate_output(context, user_id)
        return status


__all__ = ["AcceptTaskOutput", "ResearchTaskExecution"]
