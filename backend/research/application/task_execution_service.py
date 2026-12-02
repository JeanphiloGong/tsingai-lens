"""Research-owned orchestration around direct Agent Task execution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from agent_core.application.agent_task_execution import AgentTaskExecution
from agent_core.repositories.agent_task_repository import (
    AgentTaskRepository,
    TaskExecutionContext,
)
from exceptions import RequestInvalidException, ResourceConflictException, ResourceNotFoundException
from infra.persistence import database
from infra.persistence.postgres.models.work_item import WorkItemORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from sqlalchemy import select


AcceptTaskOutput = Callable[[TaskExecutionContext, str], Awaitable[None]]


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
                    data={"code": "research_revision_conflict"}
                )
            actions = {
                "reconstructing_experiments": "reconstruct_experiments",
                "validating_evidence": "validate_evidence",
            }
            action = actions.get(item.current_stage)
            if action is None:
                raise RequestInvalidException(
                    data={"code": "research_stage_invalid"}
                )
            task_id = f"task_{uuid4().hex}"
            initial_content = (
                "Reconstruct the experiments for this research objective. "
                "Read the available sources, update paper_experiment_drafts "
                "in the checkpoint, and continue until the current step's "
                "completion condition is satisfied."
                if item.current_stage == "reconstructing_experiments"
                else (
                    "Validate the PaperExperiment output for this research objective. "
                    "Read any missing Sources, call propose_evidence_extraction with "
                    "canonical Source labels, and preserve unresolved issues when the "
                    "evidence is insufficient."
                )
            )
            await self.agent_tasks.insert_research_task(
                db,
                task_id=task_id,
                work_item_id=work_item_id,
                work_item_revision=expected_revision,
                stage=item.current_stage,
                action=action,
                initial_message={
                    "message_id": f"msg_{uuid4().hex}",
                    "created_at": datetime.now(UTC).isoformat(),
                    "role": "user",
                    "content": initial_content,
                    "source_contexts": [],
                },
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
