"""Read-side orchestration for the Dataset Workbench."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_training_data.repositories.training_data_candidate_repository import (
    CandidateQueryPage,
    training_data_candidate_repository,
)
from agent_training_data.repositories.training_data_job_repository import (
    TrainingDataSummary,
    training_data_job_repository,
)
from infra.persistence import database


@dataclass(frozen=True)
class CandidateWorkbenchPage:
    page: CandidateQueryPage
    summary: TrainingDataSummary


async def list_workbench_page(
    *,
    completed_from: datetime | None,
    completed_to: datetime | None,
    task_families: tuple[str, ...],
    status: str | None,
    newest_first: bool,
    offset: int,
    limit: int,
) -> CandidateWorkbenchPage:
    async with database.AsyncSessionLocal() as db:
        page = await training_data_candidate_repository.list_all(
            db,
            completed_from=completed_from,
            completed_to=completed_to,
            task_families=task_families,
            status=status,
            newest_first=newest_first,
            offset=offset,
            limit=limit,
        )
        summary = await training_data_job_repository.read_summary(db)
    return CandidateWorkbenchPage(page=page, summary=summary)


__all__ = ["CandidateWorkbenchPage", "list_workbench_page"]
