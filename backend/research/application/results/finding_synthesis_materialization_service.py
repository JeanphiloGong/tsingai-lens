"""Materialize Finding synthesis proposals from fixed experiment selections."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime

from agent_core.repositories.agent_task_repository import TaskExecutionContext
from research.domain.comparison_group import ComparisonGroup, ComparisonGroupMember
from research.domain.finding import Finding
from research.domain.scientific_fact import ScientificContext
from exceptions import RequestInvalidException, ResourceConflictException, ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveExperimentSelectionORM,
    ObjectiveResearchORM,
)
from infra.persistence.postgres.models.work_item import (
    ResearchWorkItemRevisionORM,
    WorkItemORM,
)
from infra.persistence.postgres.models.workspace import WorkspaceORM
from research.repositories.objective_repository import ObjectiveRepo
from pydantic import ValidationError
from research.repositories.comparison_group_repository import ComparisonGroupRepository
from research.repositories.experiment_finding_repository import ExperimentFindingRepository
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from research.application.results.evidence_review import (
    CONTRACT,
    conflict,
    invalid,
    verify_review,
)
from research.application.results.finding_synthesis_proposal_contract import (
    finding_synthesis_digest,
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
                {k: raw[k] for k in FindingSynthesisArguments.model_fields if k in raw}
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
                .join(WorkspaceORM)
                .where(WorkItemORM.work_item_id == context.work_item_id,
                       WorkspaceORM.owner_user_id == user_id)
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
            objective_row = await db.get(
                ObjectiveResearchORM, (item.workspace_id, item.objective_id),
                with_for_update=True,
            )
            analysis = await db.get(
                ObjectiveAnalysisORM, (item.workspace_id, item.objective_id, analysis_version),
                with_for_update=True,
            )
            if objective_row is None or analysis is None:
                raise ResourceConflictException("Analysis unavailable",
                                               data={"code": "research_revision_conflict"})
            if item.revision != context.work_item_revision:
                if analysis.payload.get("finding_task_id") == context.task_id:
                    return await self.findings.list_findings(
                        db, item.workspace_id, item.objective_id, analysis_version,
                    )
                raise ResourceConflictException("Stale Work Item",
                                               data={"code": "research_revision_conflict"})
            await self.work_items.lock_stage(db, context, user_id)
            if item.current_stage != "synthesizing_findings":
                raise RequestInvalidException(data={"code": "research_stage_invalid"})
            if (
                objective_row.payload.get("active_analysis_version") != analysis_version
                or objective_row.payload.get("published_analysis_version") == analysis_version
                or analysis.status != "running"
                or analysis.payload.get("finding_task_id")
                or analysis.payload.get("work_item_id") != item.work_item_id
            ):
                raise ResourceConflictException("Stale analysis",
                                               data={"code": "research_revision_conflict"})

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

            stored = await self.selections.list_selections(
                db, item.workspace_id, item.objective_id, analysis_version
            )
            if sorted(linked_selection_ids) != sorted(
                s.selection_id for s in stored
            ) or selection_ids_by_key != {
                f"selection-{i}": key for i, key in enumerate(sorted(linked_selection_ids), 1)
            }:
                invalid("research_finding_selection_unknown")
            data = analysis.payload
            snapshot, accepted_task_id = await verify_review(
                db, item, objective_row.payload, data, linked_selection_ids
            )
            if (
                "proposal_version" not in research_state
                and data["analysis_contract_version"] == "research-work-item.v1"
                and "coverage" not in data
            ):
                original = {
                    key: snapshot[key]
                    for key in ("objective_id", "question", "variables", "outcomes")
                }
                if objective_snapshot != dict(original, analysis_version=analysis_version):
                    conflict()
                digest = finding_synthesis_digest(proposal, legacy=True)
            else:
                if (
                    research_state.get("proposal_version") != CONTRACT
                    or research_state.get("selection_task_id") != accepted_task_id
                    or research_state.get("coverage") != data.get("coverage", [])
                    or objective_snapshot != dict(snapshot, analysis_version=analysis_version)
                ):
                    conflict()
                digest = finding_synthesis_digest(proposal)
            if raw.get("proposal_digest") != digest:
                invalid("research_finding_proposal_invalid")
            gaps = []
            if not linked_selection_ids:
                coverage = data["coverage"]
                incomplete = any(c["status"] == "incomplete" for c in coverage)
                expected = "coverage_incomplete" if incomplete else "insufficient_evidence"
                if proposal.disposition != expected or proposal.syntheses:
                    invalid("research_finding_proposal_invalid")
                checked = {c["document_id"] for c in coverage if c["status"] == "excluded"}
                for gap in proposal.gaps:
                    ids = sorted(set(gap.document_ids))
                    if not set(ids) <= checked or len(ids) != len(gap.document_ids):
                        invalid()
                    key = _stable_id(
                        "gap",
                        item.workspace_id,
                        item.objective_id,
                        analysis_version,
                        ids,
                        gap.missing_evidence.casefold(),
                    )
                    if any(g["gap_id"] == key for g in gaps):
                        invalid()
                    gaps.append(dict(gap.model_dump(), document_ids=ids, gap_id=key))
            elif not proposal.syntheses:
                invalid("research_finding_proposal_invalid")
            abstentions = []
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
                    if entry.synthesis_status == "insufficient_confirmation":
                        abstentions.append({"statement": entry.statement,
                                            "selection_ids": list(selection_ids),
                                            "limitations": list(entry.limitations)})
                        continue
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
                            if (
                                comparison is None
                                or comparison.status != "ready"
                                or comparison.relation_status not in {"direct", "derived"}
                                or comparison.outcome != selection.outcome
                            ):
                                raise RequestInvalidException(
                                    data={"code": "research_finding_selection_invalid"}
                                )
                            comparisons.append(comparison)
                        selections.append(selection)
                        experiment_ids.add(selection.experiment_id)
                    if not comparisons or any(not s.comparison_keys for s in selections):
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
                                    comparability=group_status,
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

            now = datetime.now(UTC)
            disposition = proposal.disposition or (
                "conclusion" if formal_findings else "insufficient_confirmation"
            )
            reasons = proposal.reasons or [s.statement for s in proposal.syntheses]
            analysis.status = "succeeded"
            analysis.updated_at = now
            analysis.payload = {
                **analysis.payload,
                "status": "succeeded",
                "phase": "published" if formal_findings else "abstained",
                "completed_at": now.isoformat(),
                "finding_task_id": context.task_id,
                "disposition": disposition,
                "reasons": reasons,
                "gaps": gaps,
                "abstention_reason": None if formal_findings else disposition,
                "abstention_note": None if formal_findings else " ".join(reasons),
                "abstentions": abstentions,
            }
            if formal_findings:
                await ObjectiveRepo.publish_analysis(db, analysis)
            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=(("objective_analysis", str(analysis_version)),)
                + tuple(("comparison_group", group.group_id) for group in formal_groups)
                + tuple(("finding", finding.finding_id) for finding in formal_findings),
                next_stage="completed",
                status="completed",
            )
            return tuple(formal_findings)


__all__ = ["FindingSynthesisMaterializationService"]
