"""Materialize Agent Selection proposals into Research-owned records."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_core.repositories.agent_task_repository import TaskExecutionContext
from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence import database
from infra.persistence.postgres.models.objective import ObjectiveAnalysisORM, ObjectiveResearchORM
from infra.persistence.postgres.models.work_item import (
    ResearchWorkItemRevisionORM,
    ResearchWorkItemTaskORM,
    WorkItemORM,
)
from infra.persistence.postgres.models.workspace import WorkspaceORM
from research.application.results.evidence_review import (
    CONTRACT,
    check_links,
    conflict,
    invalid,
    review,
    review_inputs,
)
from research.application.results.selection_proposal_contract import (
    selection_proposal_digest,
    SelectionProposalArguments,
    latest_selection_proposal,
)
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
)
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.work_item_repository import WorkItemRepository
from pydantic import ValidationError
from sqlalchemy import select


@dataclass(frozen=True)
class SelectionMaterializationInput:
    """Trusted checkpoint facts required to materialize a Selection."""

    analysis_version: int
    revision_ids_by_key: Mapping[str, int]


def _stable_selection_id(
    *,
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
    experiment_id: str,
    experiment_version: int,
    outcome: str,
    measurement_keys: tuple[str, ...],
    comparison_keys: tuple[str, ...],
) -> str:
    payload = json.dumps(
        {
            "workspace_id": workspace_id,
            "objective_id": objective_id,
            "analysis_version": analysis_version,
            "experiment_id": experiment_id,
            "experiment_version": experiment_version,
            "outcome": outcome,
            "measurement_keys": sorted(measurement_keys),
            "comparison_keys": sorted(comparison_keys),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sel_" + hashlib.sha256(payload).hexdigest()[:28]


def _materialization_input(
    checkpoint: Mapping[str, Any],
) -> SelectionMaterializationInput:
    research_state = checkpoint.get("research_state")
    if not isinstance(research_state, Mapping):
        raise RequestInvalidException(
            data={"code": "research_selection_proposal_invalid"}
        )

    snapshot = research_state.get("objective_snapshot")
    analysis_version = (
        snapshot.get("analysis_version")
        if isinstance(snapshot, Mapping)
        else None
    )
    if type(analysis_version) is not int or analysis_version < 1:
        raise RequestInvalidException(
            data={"code": "research_selection_proposal_invalid"}
        )

    raw_revisions = research_state.get("paper_experiment_revisions")
    if not isinstance(raw_revisions, list):
        raise RequestInvalidException(
            data={"code": "research_selection_experiment_unknown"}
        )

    revision_ids_by_key: dict[str, int] = {}
    for raw_revision in raw_revisions:
        if not isinstance(raw_revision, Mapping):
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            )
        experiment_key = str(raw_revision.get("experiment_key") or "").strip()
        revision_id = raw_revision.get("revision_id")
        if (
            not experiment_key
            or experiment_key in revision_ids_by_key
            or type(revision_id) is not int
            or revision_id < 1
        ):
            raise RequestInvalidException(
                data={"code": "research_selection_experiment_unknown"}
            )
        revision_ids_by_key[experiment_key] = revision_id

    return SelectionMaterializationInput(
        analysis_version=analysis_version,
        revision_ids_by_key=revision_ids_by_key,
    )


class SelectionMaterializationService:
    """Validate a completed Selection Task and commit its Research outputs."""

    def __init__(
        self,
        work_items: WorkItemRepository,
        selections: ObjectiveExperimentSelectionRepository,
        paper_experiments: PaperExperimentRepository,
    ) -> None:
        self.work_items = work_items
        self.selections = selections
        self.paper_experiments = paper_experiments

    async def materialize(
        self,
        *,
        context: TaskExecutionContext,
        user_id: str,
    ) -> tuple[ObjectiveExperimentSelection, ...]:
        if context.work_item_id is None or context.work_item_revision is None:
            raise RequestInvalidException(
                data={"code": "research_stage_result_invalid"}
            )
        raw = latest_selection_proposal(context.checkpoint)
        if raw is None or not isinstance(raw.get("selections"), list):
            raise RequestInvalidException(
                data={"code": "research_selection_proposal_invalid"}
            )
        materialization_input = _materialization_input(context.checkpoint)
        state = context.checkpoint["research_state"]
        version = materialization_input.analysis_version

        async with database.AsyncSessionLocal() as db, db.begin():
            item = await db.scalar(
                select(WorkItemORM)
                .join(WorkspaceORM)
                .where(
                    WorkItemORM.work_item_id == context.work_item_id,
                    WorkspaceORM.owner_user_id == user_id,
                )
                .with_for_update()
            )
            if item is None or item.workspace_id != context.workspace_id:
                raise RequestInvalidException(
                    data={"code": "research_work_item_not_found"}
                )
            if item.objective_id is None:
                raise RequestInvalidException(
                    data={"code": "research_selection_proposal_invalid"}
                )
            if item.revision != context.work_item_revision:
                existing = await self._read_existing_completion(
                    db,
                    work_item_id=context.work_item_id,
                    task_id=context.task_id,
                    workspace_id=context.workspace_id,
                    objective_id=item.objective_id,
                    version=version,
                )
                if existing is not None:
                    return existing
                raise ResourceConflictException(
                    "research Work Item revision is stale",
                    data={"code": "research_revision_conflict"},
                )
            if item.current_stage != "selecting_experiments":
                raise RequestInvalidException(
                    data={"code": "research_stage_invalid"}
                )

            await self.work_items.lock_stage(db, context, user_id)
            objective = await db.get(
                ObjectiveResearchORM, (item.workspace_id, item.objective_id), with_for_update=True,
            )
            analysis = await db.get(
                ObjectiveAnalysisORM,
                (item.workspace_id, item.objective_id, version),
                with_for_update=True,
            )
            if (
                not objective
                or not analysis
                or analysis.status != "running"
                or objective.payload.get("active_analysis_version") != version
                or objective.payload.get("published_analysis_version") == version
                or analysis.payload.get("work_item_id") != item.work_item_id
                or analysis.payload.get("selection_task_id")
                or analysis.payload.get("finding_task_id")
            ):
                conflict()
            snapshot, reviewed = await review_inputs(db, item, objective.payload, item.revision)
            inputs = [
                dict(document_id=d, preparation_fingerprint=r["preparation_fingerprint"])
                for d, r in reviewed.items()
            ]
            ids = await self.work_items.reconstruction_outputs(
                db, item.work_item_id, "paper_experiment"
            )
            expected = {f"experiment-{i}": int(v) for i, v in enumerate(ids, 1)}
            if expected != materialization_input.revision_ids_by_key:
                invalid("research_selection_experiment_unknown")
            revisions = {}
            for key, revision_id in expected.items():
                stored = await self.paper_experiments.read_revision_by_id(db, revision_id)
                if stored is None:
                    invalid("research_selection_experiment_unknown")
                revisions[key] = stored.revision
            check_links(reviewed, revisions)
            legacy = (
                analysis.payload.get("analysis_contract_version") == "research-work-item.v1"
                and "proposal_version" not in state
                and "document_inputs" not in state
                and state.get("stage") == "selecting_experiments"
            )
            if legacy:
                from research.application.results.legacy_review import recover_selection

                old_snapshot = {
                    k: snapshot[k]
                    for k in (
                        "objective_id",
                        "question",
                        "variables",
                        "outcomes",
                        "constraints",
                    )
                }
                if (
                    state["objective_snapshot"] != dict(old_snapshot, analysis_version=version)
                    or sorted(
                        analysis.payload.get("document_inputs", []),
                        key=lambda r: r["document_id"],
                    )
                    != inputs
                ):
                    conflict()
                raw = recover_selection(raw, reviewed, revisions)
            elif (
                analysis.payload.get("analysis_contract_version") != CONTRACT
                or state.get("proposal_version") != CONTRACT
                or analysis.payload.get("document_inputs") != inputs
                or state.get("document_inputs") != inputs
                or state["objective_snapshot"] != dict(snapshot, analysis_version=version)
                or analysis.payload.get("objective_snapshot") != snapshot
            ):
                conflict()
            try:
                proposal = SelectionProposalArguments.model_validate(
                    {"selections": raw["selections"], "coverage": raw.get("coverage")}
                )
            except ValidationError as exc:
                raise RequestInvalidException(
                    data={"code": "research_selection_proposal_invalid"}
                ) from exc
            if not legacy and selection_proposal_digest(proposal) != raw.get("proposal_digest"):
                invalid("research_selection_proposal_invalid")
            coverage = review(proposal, reviewed, revisions)

            formal: list[ObjectiveExperimentSelection] = []
            try:
                for entry in proposal.selections:
                    revision_id = expected[entry.experiment_key]
                    revision = revisions[entry.experiment_key]
                    selection = ObjectiveExperimentSelection(
                        selection_id=_stable_selection_id(
                            workspace_id=item.workspace_id,
                            objective_id=item.objective_id,
                            analysis_version=materialization_input.analysis_version,
                            experiment_id=revision.experiment_id,
                            experiment_version=revision.experiment_version,
                            outcome=entry.outcome,
                            measurement_keys=tuple(entry.measurement_keys),
                            comparison_keys=tuple(entry.comparison_keys),
                        ),
                        objective_id=item.objective_id,
                        analysis_version=materialization_input.analysis_version,
                        experiment_id=revision.experiment_id,
                        experiment_version=revision.experiment_version,
                        outcome=entry.outcome,
                        measurement_keys=tuple(entry.measurement_keys),
                        comparison_keys=tuple(entry.comparison_keys),
                        missing_context=tuple(entry.missing_context),
                        reasons=(entry.reason,),
                        limitations=tuple(entry.limitations),
                    )
                    await self.selections.add_selection(
                        db,
                        item.workspace_id,
                        selection,
                        revision_id=revision_id,
                    )
                    formal.append(selection)
            except ValueError as exc:
                raise RequestInvalidException(
                    data={"code": "research_selection_reference_invalid"}
                ) from exc

            analysis.payload = dict(
                analysis.payload,
                selection_task_id=context.task_id,
                objective_snapshot=snapshot,
                coverage=coverage,
                selection_revision=item.revision,
                selection_ids=sorted(s.selection_id for s in formal),
                revision_ids=ids,
                source_versions={d: r["source_version"] for d, r in reviewed.items()},
            )
            await self.work_items.commit_task_revisions(
                db,
                work_item_id=context.work_item_id,
                user_id=user_id,
                task_id=context.task_id,
                expected_revision=context.work_item_revision,
                revision_ids=tuple(
                    ("objective_experiment_selection", selection.selection_id)
                    for selection in formal
                ),
                next_stage="synthesizing_findings",
            )
            return tuple(formal)

    async def _read_existing_completion(
        self,
        db,
        *,
        work_item_id: str,
        task_id: str,
        workspace_id: str,
        objective_id: str,
        version: int,
    ) -> tuple[ObjectiveExperimentSelection, ...] | None:
        analysis = await db.get(ObjectiveAnalysisORM, (workspace_id, objective_id, version))
        if (
            not analysis
            or analysis.payload.get("work_item_id") != work_item_id
            or analysis.payload.get("selection_task_id") != task_id
            or not analysis.payload.get("coverage")
        ):
            return None
        task_link = await db.scalar(
            select(ResearchWorkItemTaskORM.task_id).where(
                ResearchWorkItemTaskORM.work_item_id == work_item_id,
                ResearchWorkItemTaskORM.task_id == task_id,
                ResearchWorkItemTaskORM.stage == "selecting_experiments",
            )
        )
        if task_link is None:
            return None
        selection_ids = tuple(
            await db.scalars(
                select(ResearchWorkItemRevisionORM.revision_id)
                .where(
                    ResearchWorkItemRevisionORM.work_item_id == work_item_id,
                    ResearchWorkItemRevisionORM.stage == "selecting_experiments",
                    ResearchWorkItemRevisionORM.revision_kind
                    == "objective_experiment_selection",
                    ResearchWorkItemRevisionORM.role == "output",
                )
                .order_by(ResearchWorkItemRevisionORM.created_at)
            )
        )
        if sorted(selection_ids) != analysis.payload.get("selection_ids"):
            return None
        selections = []
        for selection_id in selection_ids:
            selection = await self.selections.read_selection(
                db,
                workspace_id,
                selection_id,
            )
            if selection is None:
                return None
            selections.append(selection)
        return tuple(selections)


__all__ = ["SelectionMaterializationService"]
