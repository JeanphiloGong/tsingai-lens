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
from research.application.paper_experiment_service import scope_for
from research.application.results.evidence_review import (
    CONTRACT,
    review_inputs,
    verify_review,
    invalid,
    check_links,
)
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


async def _selection_task_state(
    db, item: WorkItemORM, *, retry_task_id: str | None = None
) -> tuple[dict, dict]:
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
    snapshot, reviewed = await review_inputs(db, item, payload, item.revision)
    document_inputs = [
        dict(document_id=doc, preparation_fingerprint=r["preparation_fingerprint"])
        for doc, r in reviewed.items()
    ]
    latest = await db.scalar(
        select(ObjectiveAnalysisORM)
        .where(
            ObjectiveAnalysisORM.workspace_id == item.workspace_id,
            ObjectiveAnalysisORM.objective_id == item.objective_id,
        )
        .order_by(ObjectiveAnalysisORM.analysis_version.desc())
        .limit(1)
        .with_for_update()
    )
    if (
        latest is not None
        and latest.status == "running"
        and latest.payload.get("work_item_id") == item.work_item_id
        and latest.payload.get("analysis_contract_version") == CONTRACT
        and latest.payload.get("objective_snapshot") == snapshot
        and not latest.payload.get("selection_task_id")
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
        if (
            retry_task_id is not None
            and latest is not None
            and latest.status == "running"
            and latest.analysis_version == payload.get("active_analysis_version")
            and latest.analysis_version != payload.get("published_analysis_version")
            and latest.payload.get("phase") == "selection_ready"
            and latest.payload.get("work_item_id") == item.work_item_id
            and not latest.payload.get("selection_task_id")
            and not latest.payload.get("finding_task_id")
        ):
            # Share the transaction with the new Task and version. A failed
            # admission rolls back the old status and the active pointer too.
            latest.status = "failed"
            latest.updated_at = now
            latest.payload = dict(
                latest.payload,
                status="failed",
                phase="failed",
                completed_at=now.isoformat(),
                error_code="research_analysis_superseded",
                error_message="A new screening attempt replaced this analysis.",
                superseded_by_analysis_version=analysis_version,
                superseded_task_id=retry_task_id,
            )
        analysis_payload = {
            "workspace_id": item.workspace_id,
            "objective_id": item.objective_id,
            "analysis_version": analysis_version,
            "document_inputs": document_inputs,
            "analysis_contract_version": CONTRACT,
            "objective_snapshot": snapshot,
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

    links = await WorkItemRepository().reconstruction_outputs(
        db, item.work_item_id, "paper_experiment"
    )
    paper_experiments = PaperExperimentRepository()
    revision_state: list[dict] = []
    model_experiments: list[dict] = []
    revisions = {}
    for index, link in enumerate(links, start=1):
        try:
            revision_id = int(link)
        except (TypeError, ValueError) as exc:
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            ) from exc
        stored = await paper_experiments.read_revision_by_id(db, revision_id)
        if stored is None:
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            )
        if stored.revision.document_id not in reviewed:
            invalid("research_selection_experiment_unknown")
        experiment_key = f"experiment-{index}"
        revisions[experiment_key] = stored.revision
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
                "document_id": stored.revision.document_id,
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
    check_links(reviewed, revisions)
    source_ledger = [
        dict(
            document_id=doc,
            source_ref=source["source_ref"],
            source_kind=source["source_kind"],
            content_digest=source["source_digest"],
            status="read",
        )
        for doc, record in reviewed.items()
        for source in record["sources"].values()
    ]

    objective_snapshot = dict(snapshot, analysis_version=analysis_version)
    state = {
        "proposal_version": CONTRACT,
        "document_inputs": document_inputs,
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
        "documents": [
            dict(document_id=doc, screening=row["screening"]) for doc, row in reviewed.items()
        ],
        "experiments": model_experiments,
        "instructions": (
            "Review each document once. Match experiments by document_id. Select only "
            "directly bound measurements. Keep simulated, partial and uncertain results "
            "as limited observations. An incomplete review cannot justify exclusion. "
            "For each coverage observation choose the origin from that document's screening field. "
            "1. If screening is null, use experiment_key and measurement_key together. "
            "Copy that measurement's result_text verbatim into statement, even for an "
            "incomplete paper. Keep each relevant result_text separate. Omit source_label. "
            "2. If screening is an object, use a key from screening.sources as source_label "
            "and copy an exact excerpt of its quote into statement. "
            "A source_ref such as a block ID is never a source_label. "
            "Include limitations with each observation. Use observations=[] if none qualify."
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
    document_ids, snapshot = scope_for(item, payload)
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
        "proposal_version": CONTRACT,
        "objective_snapshot": snapshot,
        "document_ids": document_ids,
        "seed_document_ids": seed_document_ids,
        "reading_sources": reading_sources,
        "current_step": "read_seed_sources",
        "next_actions": [
            "Read the seed paper Sources before opening other intake documents.",
            "Submit a full experiment draft or a source-backed screening note for every document.",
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
        with_for_update=True,
    )
    if objective_row is None:
        raise ResourceNotFoundException(data={"code": "objective_not_found"})
    payload = objective_row.payload or {}
    analysis_version = payload.get("active_analysis_version")
    if type(analysis_version) is not int or analysis_version < 1:
        raise ResourceConflictException(
            "research Objective has no active analysis snapshot",
            data={"code": "research_revision_conflict"},
        )
    analysis = await db.get(
        ObjectiveAnalysisORM,
        (item.workspace_id, item.objective_id, analysis_version),
        with_for_update=True,
    )
    if (
        analysis is None
        or analysis.status != "running"
        or analysis.payload.get("work_item_id") != item.work_item_id
        or payload.get("published_analysis_version") == analysis_version
    ):
        raise ResourceConflictException(
            "research Objective has no matching running analysis",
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
    snapshot, accepted_task_id = await verify_review(
        db, item, payload, analysis.payload, selection_ids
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
                "measurements": [
                    _jsonable(asdict(m))
                    for m in stored.revision.measurements
                    if m.measurement_key in selection.measurement_keys
                ],
                "comparisons": comparisons,
                "missing_context": list(selection.missing_context),
                "limitations": list(selection.limitations),
            }
        )
    state = {
        "stage": "synthesizing_findings",
        "proposal_version": CONTRACT,
        "selection_task_id": accepted_task_id,
        "coverage": analysis.payload.get("coverage", []),
        "objective_snapshot": dict(snapshot, analysis_version=analysis_version),
        "finding_selection_refs": references,
        "finding_proposals": [],
        "current_step": "synthesize_findings",
        "next_actions": [
            (
                "Submit a synthesis for the selected dimensions"
                if selection_ids
                else "Report the coverage limit or document-backed evidence gaps"
            )
        ],
    }
    model_state = {
        "objective": state["objective_snapshot"],
        "coverage": [
            {k: v for k, v in row.items() if k != "experiments"} for row in state["coverage"]
        ],
        "selections": model_selections,
        "instructions": (
            "Group only selections that describe the same changed variables and outcome. "
            "Derive factors, outcome and direction from the comparisons. Submit one "
            "complete synthesis entry for each Finding dimension. Use insufficient_confirmation "
            "when a selected measurement lacks a supported comparison."
            if selection_ids
            else "Return syntheses=[] and reasons. Use coverage_incomplete with gaps=[] if any "
            "document is incomplete, otherwise insufficient_evidence with grounded gaps."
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
        except (RequestInvalidException, ResourceConflictException) as exc:
            if (
                isinstance(exc, ResourceConflictException)
                and (exc.data or {}).get("code") != "prepared_document_input_stale"
            ):
                raise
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
        revalidate_task_id: str | None = None,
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
            if revalidate_task_id is not None:
                if (
                    retry_task_id is not None
                    or revalidate_task_id != task_id
                    or status != "completed"
                    or not item.blocked_reason
                    or item.current_stage != "selecting_experiments"
                ):
                    raise ResourceConflictException(
                        "Attempt changed", data={"code": "research_revision_conflict"}
                    )
                retryable = False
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
                research_state, model_state = await _selection_task_state(
                    db, item, retry_task_id=retry_task_id
                )
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Select the PaperExperiment measurements and comparisons that "
                    "answer the current Objective. Choose only measurements with direct "
                    "binding and ready comparisons with direct or derived relations. Include "
                    "the matching measurements on both sides of each chosen comparison. "
                    "Use the local keys in the supplied state. Explain any evidence gaps "
                    "and limitations. Always call propose_objective_selection with coverage "
                    "for every document and selections (empty when nothing qualifies). "
                    "Keep missing pages incomplete. Follow the observation instructions "
                    "in the supplied state for each document.\n\n"
                    + json.dumps(model_state, ensure_ascii=False)
                )
            elif action == "synthesize_findings":
                research_state, model_state = await _finding_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Call propose_finding_synthesis once with the complete result. "
                    "Use only the local selection keys or reviewed document IDs provided. "
                    "Keep the limitations of the selected evidence. For a percentage difference "
                    "report target minus baseline in percentage points, without inferring "
                    "statistical significance.\n\n"
                    + json.dumps(model_state, ensure_ascii=False)
                )
            else:
                research_state = await _experiment_task_state(db, item)
                initial_checkpoint = {"research_state": research_state}
                content = (
                    "Reconstruct the paper-local experiments that address objective_snapshot. "
                    "Use the seed papers and reading_sources as leads. Review every paper "
                    "in document_ids. Reuse completed reads.\n"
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
                    "4. For every document in scope call propose_paper_experiment_draft. "
                    "If no experiment can be grounded, cite read source_labels and a "
                    "screening_note. Keep screening_complete false for missing pages. "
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
