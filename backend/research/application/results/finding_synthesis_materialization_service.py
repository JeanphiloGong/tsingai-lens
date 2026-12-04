"""Materialize Finding synthesis proposals from fixed experiment selections."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from agent_core.repositories.agent_task_repository import TaskExecutionContext
from domain.core.comparison_group import ComparisonGroup, ComparisonGroupMember
from domain.core.finding import Finding
from domain.core.scientific_fact import ScientificContext
from exceptions import RequestInvalidException, ResourceConflictException, ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveExperimentSelectionORM,
)
from infra.persistence.postgres.models.work_item import (
    ResearchWorkItemRevisionORM,
    ResearchWorkItemTaskORM,
    WorkItemORM,
)
from pydantic import ValidationError
from repositories.comparison_group_repository import ComparisonGroupRepository
from repositories.experiment_finding_repository import ExperimentFindingRepository
from repositories.paper_experiment_repository import PaperExperimentRepository
from research.application.results.finding_synthesis_proposal_contract import (
    FindingSynthesisArguments,
    latest_finding_synthesis,
)
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
    load_experiment_selection,
)
from research.repositories.work_item_repository import WorkItemRepository
from sqlalchemy import select


_STATUS_TO_GROUP_STATUS = {
    "agreement": "comparable",
    "conflict": "comparable",
    "condition_dependent": "conditional",
    "insufficient_confirmation": "insufficient",
}


def _stable_id(prefix: str, *values: object) -> str:
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str).encode()
    return f"{prefix}_" + hashlib.sha256(payload).hexdigest()[:28]


class FindingSynthesisMaterializationService:
    def __init__(
        self,
        work_items: WorkItemRepository,
        selections: ObjectiveExperimentSelectionRepository,
        paper_experiments: PaperExperimentRepository,
        groups: ComparisonGroupRepository,
        findings: ExperimentFindingRepository,
    ) -> None:
        self.work_items = work_items
        self.selections = selections
        self.paper_experiments = paper_experiments
        self.groups = groups
        self.findings = findings

    async def materialize(
        self,
        *,
        context: TaskExecutionContext,
        user_id: str,
    ) -> tuple[Finding, ...]:
        if context.work_item_id is None or context.work_item_revision is None:
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        raw = latest_finding_synthesis(context.checkpoint)
        if raw is None or not isinstance(raw.get("syntheses"), list):
            raise RequestInvalidException(
                data={"code": "research_finding_proposal_invalid"}
            )
        try:
            proposal = FindingSynthesisArguments.model_validate(
                {"syntheses": raw["syntheses"]}
            )
        except ValidationError as exc:
            raise RequestInvalidException(
                data={"code": "research_finding_proposal_invalid"}
            ) from exc

        research_state = context.checkpoint.get("research_state")
        if not isinstance(research_state, Mapping):
            raise RequestInvalidException(
                data={"code": "research_finding_selection_unknown"}
            )
        refs = research_state.get("finding_selection_refs", ())
        if not isinstance(refs, list):
            raise RequestInvalidException(
                data={"code": "research_finding_selection_unknown"}
            )
        selection_ids_by_key = {
            str(item.get("selection_key")): str(item.get("selection_id"))
            for item in refs
            if isinstance(item, Mapping)
            and str(item.get("selection_key") or "").strip()
            and str(item.get("selection_id") or "").strip()
        }
        if len(selection_ids_by_key) != len(refs):
            raise RequestInvalidException(
                data={"code": "research_finding_selection_unknown"}
            )
        objective_snapshot = research_state.get("objective_snapshot")
        analysis_version = (
            objective_snapshot.get("analysis_version")
            if isinstance(objective_snapshot, Mapping)
            else None
        )
        if type(analysis_version) is not int or analysis_version < 1:
            raise RequestInvalidException(
                data={"code": "research_finding_proposal_invalid"}
            )

        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .where(WorkItemORM.work_item_id == context.work_item_id)
                .with_for_update()
            )
            if item is None or item.workspace_id != context.workspace_id:
                raise ResourceNotFoundException(
                    data={"code": "research_work_item_not_found"}
                )
            if item.objective_id is None:
                raise RequestInvalidException(
                    data={"code": "research_finding_proposal_invalid"}
                )
            if item.revision != context.work_item_revision:
                existing = await self._read_existing_completion(
                    db,
                    work_item_id=context.work_item_id,
                    task_id=context.task_id,
                    workspace_id=context.workspace_id,
                )
                if existing is not None and item.current_stage == "completed":
                    return existing
                raise ResourceConflictException(
                    "research Work Item revision is stale",
                    data={"code": "research_revision_conflict"},
                )
            if item.current_stage != "synthesizing_findings":
                raise RequestInvalidException(
                    data={"code": "research_stage_invalid"}
                )
            analysis = await db.scalar(
                select(ObjectiveAnalysisORM).where(
                    ObjectiveAnalysisORM.workspace_id == item.workspace_id,
                    ObjectiveAnalysisORM.objective_id == item.objective_id,
                    ObjectiveAnalysisORM.analysis_version == analysis_version,
                )
            )
            if analysis is None:
                raise ResourceConflictException(
                    "research analysis snapshot is stale",
                    data={"code": "research_revision_conflict"},
                )

            linked_selection_ids = set(
                await db.scalars(
                    select(ResearchWorkItemRevisionORM.revision_id).where(
                        ResearchWorkItemRevisionORM.work_item_id
                        == context.work_item_id,
                        ResearchWorkItemRevisionORM.stage == "selecting_experiments",
                        ResearchWorkItemRevisionORM.revision_kind
                        == "objective_experiment_selection",
                        ResearchWorkItemRevisionORM.role == "output",
                    )
                )
            )

            formal_findings: list[Finding] = []
            formal_groups: list[ComparisonGroup] = []
            try:
                for rank, entry in enumerate(proposal.syntheses):
                    selection_ids = tuple(
                        selection_ids_by_key.get(key) for key in entry.selection_keys
                    )
                    if any(value is None for value in selection_ids):
                        raise RequestInvalidException(
                            data={"code": "research_finding_selection_unknown"}
                        )
                    if len(set(selection_ids)) != len(selection_ids):
                        raise RequestInvalidException(
                            data={"code": "research_finding_selection_invalid"}
                        )
                    if any(
                        selection_id not in linked_selection_ids
                        for selection_id in selection_ids
                    ):
                        raise RequestInvalidException(
                            data={"code": "research_finding_selection_unknown"}
                        )
                    selections = []
                    comparisons = []
                    experiment_ids = set()
                    for selection_id in selection_ids:
                        row = await db.scalar(
                            select(ObjectiveExperimentSelectionORM).where(
                                ObjectiveExperimentSelectionORM.workspace_id
                                == item.workspace_id,
                                ObjectiveExperimentSelectionORM.selection_id
                                == selection_id,
                            )
                        )
                        if row is None:
                            raise RequestInvalidException(
                                data={"code": "research_finding_selection_unknown"}
                            )
                        selection = await load_experiment_selection(db, row)
                        stored = await self.paper_experiments.read_revision_by_id(
                            db, row.revision_id
                        )
                        if stored is None:
                            raise RequestInvalidException(
                                data={"code": "research_finding_selection_unknown"}
                            )
                        selected_comparisons = {
                            comparison.comparison_key: comparison
                            for comparison in stored.revision.comparisons
                        }
                        for key in selection.comparison_keys:
                            comparison = selected_comparisons.get(key)
                            if comparison is None:
                                raise RequestInvalidException(
                                    data={"code": "research_finding_selection_invalid"}
                                )
                            comparisons.append(comparison)
                        selections.append(selection)
                        experiment_ids.add(selection.experiment_id)
                    if not comparisons:
                        raise RequestInvalidException(
                            data={"code": "research_finding_selection_invalid"}
                        )
                    factors = tuple(
                        dict.fromkeys(
                            variable.name
                            for comparison in comparisons
                            for variable in comparison.changed_variables
                        )
                    )
                    outcomes = {comparison.outcome for comparison in comparisons}
                    if len(outcomes) != 1 or not factors:
                        raise RequestInvalidException(
                            data={"code": "research_finding_dimension_invalid"}
                        )
                    directions = {
                        comparison.direction
                        for comparison in comparisons
                        if comparison.direction != "unknown"
                    }
                    direction = (
                        next(iter(directions))
                        if len(directions) == 1
                        else "unknown"
                        if not directions
                        else "mixed"
                    )
                    group_id = _stable_id(
                        "group",
                        item.workspace_id,
                        item.objective_id,
                        analysis_version,
                        selection_ids,
                    )
                    group_ids: tuple[str, ...] = ()
                    if len(experiment_ids) > 1:
                        group_status = _STATUS_TO_GROUP_STATUS[entry.synthesis_status]
                        group = ComparisonGroup(
                            group_id=group_id,
                            objective_id=item.objective_id,
                            analysis_version=analysis_version,
                            outcome=next(iter(outcomes)),
                            comparison_target="within_paper_comparison",
                            comparison_basis=tuple(
                                comparison.comparison_key for comparison in comparisons
                            ),
                            members=tuple(
                                ComparisonGroupMember(
                                    selection_id=selection.selection_id,
                                    role="included",
                                    comparability=(
                                        "unknown"
                                        if group_status == "insufficient"
                                        else group_status
                                    ),
                                    reason=entry.statement,
                                )
                                for selection in selections
                            ),
                            status=group_status,
                            limitations=tuple(entry.limitations),
                        )
                        await self.groups.add_group(db, item.workspace_id, group)
                        formal_groups.append(group)
                        group_ids = (group.group_id,)
                    assertion_strength = (
                        "causal"
                        if entry.attribution_scope == "isolated_effect"
                        else "descriptive"
                        if entry.attribution_scope == "descriptive_only"
                        else "associative"
                    )
                    finding = Finding(
                        workspace_id=item.workspace_id,
                        objective_id=item.objective_id,
                        analysis_version=analysis_version,
                        finding_id=_stable_id(
                            "finding",
                            item.workspace_id,
                            item.objective_id,
                            analysis_version,
                            selection_ids,
                            entry.statement,
                        ),
                        statement=entry.statement,
                        factors=factors,
                        outcome=next(iter(outcomes)),
                        direction=direction,
                        assertion_strength=assertion_strength,
                        attribution_scope=entry.attribution_scope,
                        synthesis_status=entry.synthesis_status,
                        certainty=entry.certainty,
                        display_rank=rank,
                        mechanisms=(),
                        scientific_context=ScientificContext(),
                        limitations=tuple(entry.limitations),
                        selection_ids=selection_ids,
                        comparison_group_ids=group_ids,
                    )
                    await self.findings.add_finding(db, finding)
                    formal_findings.append(finding)
            except ValueError as exc:
                raise RequestInvalidException(
                    data={"code": "research_finding_proposal_invalid"}
                ) from exc

            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=tuple(
                    ("comparison_group", group.group_id)
                    for group in formal_groups
                ) + tuple(
                    ("finding", finding.finding_id)
                    for finding in formal_findings
                ),
                next_stage="completed",
                status="completed",
            )
            return tuple(formal_findings)

    async def _read_existing_completion(
        self,
        db,
        *,
        work_item_id: str,
        task_id: str,
        workspace_id: str,
    ) -> tuple[Finding, ...] | None:
        task_link = await db.scalar(
            select(ResearchWorkItemTaskORM.task_id).where(
                ResearchWorkItemTaskORM.work_item_id == work_item_id,
                ResearchWorkItemTaskORM.task_id == task_id,
                ResearchWorkItemTaskORM.stage == "synthesizing_findings",
            )
        )
        if task_link is None:
            return None
        finding_ids = tuple(
            await db.scalars(
                select(ResearchWorkItemRevisionORM.revision_id)
                .where(
                    ResearchWorkItemRevisionORM.work_item_id == work_item_id,
                    ResearchWorkItemRevisionORM.stage == "synthesizing_findings",
                    ResearchWorkItemRevisionORM.revision_kind == "finding",
                    ResearchWorkItemRevisionORM.role == "output",
                )
                .order_by(
                    ResearchWorkItemRevisionORM.created_at,
                    ResearchWorkItemRevisionORM.revision_id,
                )
            )
        )
        if not finding_ids:
            return None
        findings: list[Finding] = []
        for finding_id in finding_ids:
            finding = await self.findings.read_finding(
                db,
                workspace_id,
                finding_id,
            )
            if finding is None:
                return None
            findings.append(finding)
        return tuple(findings)


__all__ = ["FindingSynthesisMaterializationService"]
