"""PostgreSQL repository for experiment analysis."""

from __future__ import annotations

from dataclasses import dataclass

from research.domain.comparison_group import ComparisonGroup
from research.domain.finding import Finding
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from research.domain.paper_experiment import PaperExperimentRevision
from infra.persistence.postgres.models.objective import ObjectiveAnalysisORM
from research.repositories.comparison_group_repository import ComparisonGroupRepository
from research.repositories.experiment_finding_repository import _add_finding
from research.repositories.objective_experiment_selection_repository import _add_selection
from research.repositories.paper_experiment_repository import (
    StoredPaperExperimentRevision,
    _add_revision,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ExperimentAnalysisWrite:
    """Complete records that must commit or roll back as one analysis graph."""

    workspace_id: str
    objective_id: str
    analysis_version: int
    revisions: tuple[PaperExperimentRevision, ...]
    selections: tuple[ObjectiveExperimentSelection, ...]
    groups: tuple[ComparisonGroup, ...]
    findings: tuple[Finding, ...]
    created_by: str | None = None

    def __post_init__(self) -> None:
        if not self.workspace_id.strip() or not self.objective_id.strip():
            raise ValueError(
                "experiment analysis write requires workspace and objective"
            )
        if self.analysis_version < 1:
            raise ValueError("experiment analysis write requires a positive version")

        revision_keys = {
            (item.experiment_id, item.experiment_version) for item in self.revisions
        }
        if len(revision_keys) != len(self.revisions):
            raise ValueError("experiment analysis write contains duplicate revisions")

        selection_ids = {item.selection_id for item in self.selections}
        if len(selection_ids) != len(self.selections):
            raise ValueError("experiment analysis write contains duplicate selections")
        if any(
            item.objective_id != self.objective_id
            or item.analysis_version != self.analysis_version
            or (item.experiment_id, item.experiment_version) not in revision_keys
            for item in self.selections
        ):
            raise ValueError("experiment analysis selection is outside the write scope")

        group_ids = {item.group_id for item in self.groups}
        if len(group_ids) != len(self.groups):
            raise ValueError("experiment analysis write contains duplicate groups")
        if any(
            item.objective_id != self.objective_id
            or item.analysis_version != self.analysis_version
            or not {member.selection_id for member in item.members} <= selection_ids
            for item in self.groups
        ):
            raise ValueError("experiment analysis group is outside the write scope")

        finding_ids = {item.finding_id for item in self.findings}
        if len(finding_ids) != len(self.findings):
            raise ValueError("experiment analysis write contains duplicate findings")
        if any(
            item.workspace_id != self.workspace_id
            or item.objective_id != self.objective_id
            or item.analysis_version != self.analysis_version
            or not set(item.selection_ids) <= selection_ids
            or not set(item.comparison_group_ids) <= group_ids
            for item in self.findings
        ):
            raise ValueError("experiment analysis Finding is outside the write scope")


@dataclass(frozen=True)
class StoredExperimentAnalysis:
    revisions: tuple[StoredPaperExperimentRevision, ...]
    selections: tuple[ObjectiveExperimentSelection, ...]
    groups: tuple[ComparisonGroup, ...]
    findings: tuple[Finding, ...]


class ExperimentAnalysisRepository:
    """Commit the graph behind one automatic analysis in one transaction."""

    backend_name = "postgresql"

    async def write_graph(
        self,
        db: AsyncSession,
        graph: ExperimentAnalysisWrite,
    ) -> StoredExperimentAnalysis:
        analysis = await db.scalar(
            select(ObjectiveAnalysisORM)
            .where(
                ObjectiveAnalysisORM.workspace_id == graph.workspace_id,
                ObjectiveAnalysisORM.objective_id == graph.objective_id,
                ObjectiveAnalysisORM.analysis_version == graph.analysis_version,
            )
            .with_for_update()
        )
        if analysis is None:
            raise ValueError("experiment analysis snapshot was not found")

        revisions = tuple(
            [
                await _add_revision(
                    db,
                    revision,
                    created_by=graph.created_by,
                )
                for revision in graph.revisions
            ]
        )
        revision_ids = {
            (
                item.revision.experiment_id,
                item.revision.experiment_version,
            ): item.revision_id
            for item in revisions
        }
        selections = tuple(
            [
                await _add_selection(
                    db,
                    graph.workspace_id,
                    selection,
                    revision_id=revision_ids[
                        (selection.experiment_id, selection.experiment_version)
                    ],
                )
                for selection in graph.selections
            ]
        )
        groups = tuple(
            [
                await ComparisonGroupRepository().add_group(
                    db, graph.workspace_id, group
                )
                for group in graph.groups
            ]
        )
        findings = tuple(
            [await _add_finding(db, finding) for finding in graph.findings]
        )
        return StoredExperimentAnalysis(
            revisions=revisions,
            selections=selections,
            groups=groups,
            findings=findings,
        )


__all__ = [
    "ExperimentAnalysisRepository",
    "ExperimentAnalysisWrite",
    "StoredExperimentAnalysis",
]


ExperimentAnalysisRepo = ExperimentAnalysisRepository()
