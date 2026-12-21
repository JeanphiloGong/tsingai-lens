"""Workspace Objective discovery executed through a Research Work Item Task."""

from __future__ import annotations

import asyncio
import json
import logging
from hashlib import sha256
from typing import Any

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from research.discovery.application.paper_understanding.workflow import (
    PaperResearchMapExtractor,
)
from research.discovery.application.question_formation import (
    QUESTION_FORMATION_PROMPT_VERSION,
)
from research.discovery.application.structured_response import (
    StructuredResponseClient,
    build_research_response_client,
)
from research.discovery.domain.objective import ObjectiveFactSet
from exceptions import ResourceConflictException
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.postgres.models.chat import AgentTaskORM
from research.discovery.application import candidate_formation, input_service
from research.discovery.application.input_service import PAPER_RESEARCH_MAP_POLICY_VERSION
from research.discovery.domain.paper_map import PreparedDocumentInput
from research.discovery.repositories.paper_map_repository import PaperMapRepo
from research.repositories.work_item_repository import WorkItemDetail, WorkItemRepository
from research.repositories.objective_repository import ObjectiveRepo
from workspace.application import workspace_service
from sqlalchemy import select

logger = logging.getLogger(__name__)


work_items = WorkItemRepository()
agent_tasks = AgentTaskRepository()


def form_candidates(
    workspace_id: str,
    *,
    document_inputs: tuple[PreparedDocumentInput, ...],
    paper_maps,
    source_inputs,
    response_client: StructuredResponseClient,
) -> tuple[ObjectiveFactSet, str | None]:
    excerpts = candidate_formation.candidate_excerpts(paper_maps, source_inputs)
    batch = candidate_formation.propose_candidate_questions(
        workspace_id,
        paper_maps=paper_maps,
        source_texts=excerpts,
        response_client=response_client,
    )
    return (
        ObjectiveFactSet(
            research_objectives_ready=bool(batch.candidates),
            document_inputs=document_inputs,
            research_objectives=tuple(
                candidate.objective for candidate in batch.candidates
            ),
        ),
        batch.abstention_reason,
    )


async def start_objective_discovery(
    workspace_id: str,
    document_ids: tuple[str, ...],
    *,
    user_id: str,
) -> WorkItemDetail:
    """Create a workspace-analysis Work Item and start its discovery Task."""
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    document_ids = tuple(sorted(document_ids))
    document_inputs = await input_service.resolve_prepared_document_inputs(
        workspace_id,
        document_ids,
    )
    await input_service.require_document_profiles(workspace_id, document_ids)
    scope = await work_items.accept(
        workspace_id=workspace_id,
        user_id=user_id,
        title="Discover research objectives",
        document_ids=[item.document_id for item in document_inputs],
    )
    detail = await work_items.begin_discovery(
        work_item_id=scope.work_item_id,
        user_id=user_id,
    )
    if detail.current_stage == "objectives_created":
        return detail
    task_id = f"task_discovery_{scope.work_item_id}"
    created = False
    async with AsyncSessionLocal() as db, db.begin():
        existing = await db.scalar(
            select(AgentTaskORM).where(AgentTaskORM.task_id == task_id)
        )
        if existing is None:
            created = True
            await agent_tasks.insert_research_task(
                db,
                task_id=task_id,
                work_item_id=scope.work_item_id,
                work_item_revision=detail.revision,
                stage="discovering_objectives",
                action="discover_objectives",
                user_id=user_id,
                initial_checkpoint={
                    "research_state": {
                        "stage": "discovering_objectives",
                        "current_step": "build_paper_maps",
                        "document_inputs": [
                            {
                                "document_id": item.document_id,
                                "preparation_fingerprint": item.preparation_fingerprint,
                            }
                            for item in document_inputs
                        ],
                    }
                },
            )
    if created:
        asyncio.create_task(
            execute_objective_discovery(
                task_id=task_id,
                work_item_id=scope.work_item_id,
                work_item_revision=detail.revision,
                workspace_id=workspace_id,
                user_id=user_id,
                document_inputs=document_inputs,
            )
        )
    return detail


async def execute_objective_discovery(
    *,
    task_id: str,
    work_item_id: str,
    work_item_revision: int,
    workspace_id: str,
    user_id: str,
    document_inputs: tuple[PreparedDocumentInput, ...],
    client: StructuredResponseClient | None = None,
) -> None:
    owns_client = client is None
    try:
        source_inputs = await input_service.load_source_inputs(
            workspace_id,
            document_inputs=document_inputs,
        )
        if client is None:
            client = await build_research_response_client()
        paper_maps = await input_service.load_or_build_paper_maps(
            workspace_id,
            document_inputs=document_inputs,
            source_inputs=source_inputs,
            paper_map_extractor=PaperResearchMapExtractor(client),
        )
        async with AsyncSessionLocal() as db, db.begin():
            for paper_map in paper_maps:
                await PaperMapRepo.replace(workspace_id, paper_map, db=db)
        facts, abstention_reason = await asyncio.to_thread(
            form_candidates,
            workspace_id,
            document_inputs=document_inputs,
            paper_maps=paper_maps,
            source_inputs=source_inputs,
            response_client=client,
        )
        checkpoint = {
            "research_state": {
                "stage": "discovering_objectives",
                "current_step": "objectives_ready",
                "document_inputs": [
                    {
                        "document_id": item.document_id,
                        "preparation_fingerprint": item.preparation_fingerprint,
                    }
                    for item in document_inputs
                ],
                "objective_count": len(facts.research_objectives),
                "abstention_reason": abstention_reason,
            }
        }
        await agent_tasks.complete_research_task(
            task_id=task_id,
            checkpoint=checkpoint,
        )
        await work_items.materialize_discovery(
            work_item_id=work_item_id,
            user_id=user_id,
            task_id=task_id,
            expected_revision=work_item_revision,
            facts=facts,
        )
    except Exception:
        logger.exception("Objective discovery failed work_item_id=%s", work_item_id)
        await agent_tasks.complete_research_task(
            task_id=task_id,
            checkpoint={
                "research_state": {
                    "stage": "discovering_objectives",
                    "current_step": "failed",
                    "error_code": "research_discovery_failed",
                }
            },
            status="failed",
        )
        try:
            await work_items.mark_failed(
                work_item_id=work_item_id,
                user_id=user_id,
                expected_revision=work_item_revision,
                reason="research_discovery_failed",
            )
        except Exception:
            logger.exception("Failed to mark discovery Work Item failed work_item_id=%s", work_item_id)
    finally:
        if owns_client and client is not None:
            client.client.close()


def _objective_discovery_fingerprint(
    document_inputs: tuple[PreparedDocumentInput, ...],
) -> str:
    return sha256(
        json.dumps(
            {
                "document_inputs": [
                    {
                        "document_id": item.document_id,
                        "preparation_fingerprint": item.preparation_fingerprint,
                    }
                    for item in document_inputs
                ],
                "paper_map_policy_version": PAPER_RESEARCH_MAP_POLICY_VERSION,
                "question_prompt_version": QUESTION_FORMATION_PROMPT_VERSION,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


__all__ = [
    "execute_objective_discovery",
    "form_candidates",
    "start_objective_discovery",
]
