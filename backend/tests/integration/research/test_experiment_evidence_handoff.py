from datetime import UTC, datetime
import asyncio
from dataclasses import asdict

import pytest
from sqlalchemy import select, update

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.repositories.agent_task_repository import TaskExecutionContext
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.work_item import WorkItemORM, ResearchWorkItemRevisionORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from infra.persistence.postgres.models.objective import ObjectiveAnalysisORM, ObjectiveResearchORM
from infra.persistence.postgres.models.workspace import DocumentORM, DocumentPreparationORM
from research.domain.objective import ResearchObjective
from research.application.experiment_evidence_service import ExperimentEvidenceService
from repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.work_item_repository import WorkItemRepository


@pytest.fixture
def evidence_work_item(postgres_session_factory):
    async def prepare() -> None:
        now = datetime.now(UTC)
        async with postgres_session_factory() as db, db.begin():
            db.add(
                WorkspaceORM(
                    workspace_id="evidence-ws",
                    owner_user_id="owner",
                    name="Evidence",
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                WorkItemORM(
                    work_item_id="evidence-item",
                    workspace_id="evidence-ws",
                    title="Reconstruct experiments",
                    kind="objective_research",
                    status="active",
                    current_stage="reconstructing_experiments",
                    document_ids=[],
                    input_revision_ids=[],
                    output_revision_ids=[],
                    revision=0,
                    created_at=now,
                    updated_at=now,
                )
            )

    asyncio.run(prepare())
    return postgres_session_factory


def test_completed_evidence_task_commits_work_item_revision(evidence_work_item):
    async def check() -> None:
        task_repository = AgentTaskRepository()
        work_items = WorkItemRepository()
        async with evidence_work_item() as db, db.begin():
            await task_repository.insert_research_task(
                db,
                task_id="evidence-task",
                work_item_id="evidence-item",
                work_item_revision=0,
                stage="reconstructing_experiments",
                action="reconstruct_experiments",
            )
            await db.execute(
                update(AgentTaskORM)
                .where(AgentTaskORM.task_id == "evidence-task")
                .values(status="completed")
            )
            detail = await work_items.commit_task_revisions(
                db,
                work_item_id="evidence-item",
                user_id="owner",
                task_id="evidence-task",
                expected_revision=0,
                revision_ids=(("paper_experiment", "paper-a:series-1:1"),),
                next_stage="validating_evidence",
            )

        assert detail.current_stage == "validating_evidence"
        assert detail.output_revision_ids == ("paper-a:series-1:1",)
        async with evidence_work_item() as db:
            row = await db.scalar(
                select(WorkItemORM).where(
                    WorkItemORM.work_item_id == "evidence-item"
                )
            )
            assert row is not None
            assert row.revision == 1

    asyncio.run(check())


def test_evidence_task_publishes_source_grounded_record(evidence_work_item):
    async def check() -> None:
        now = datetime.now(UTC)
        objective = ResearchObjective(
            workspace_id="evidence-ws",
            objective_id="objective-evidence",
            question="Does laser power affect porosity?",
            material_scope=("Alloy A",),
            variables=("laser power",),
            outcomes=("porosity",),
            mechanisms=(),
            constraints=(),
            requested_comparator=None,
            seed_document_ids=("paper-a",),
            excluded_document_ids=(),
            confidence=0.9,
            reason=None,
        )
        async with evidence_work_item() as db, db.begin():
            db.add(
                DocumentORM(
                    document_id="paper-a",
                    workspace_id="evidence-ws",
                    filename="paper-a.pdf",
                    storage_key="paper-a",
                    sha256="a" * 64,
                    status="ready",
                    size_bytes=1,
                    document_order=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                DocumentPreparationORM(
                    document_id="paper-a",
                    source_fingerprint="fp-paper-a",
                    artifact_json={
                        "blocks": [
                            {"block_id": "methods-1", "text": "Laser power was varied."}
                        ],
                        "tables": [],
                        "figures": [],
                    },
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                ObjectiveResearchORM(
                    workspace_id=objective.workspace_id,
                    objective_id=objective.objective_id,
                    rank=1,
                    origin=objective.origin,
                    payload=asdict(objective),
                    created_at=now,
                    updated_at=now,
                )
            )
            item = await db.scalar(
                select(WorkItemORM).where(WorkItemORM.work_item_id == "evidence-item")
            )
            item.objective_id = objective.objective_id
            item.document_ids = ["paper-a"]
            item.current_stage = "validating_evidence"
            task_repository = AgentTaskRepository()
            await task_repository.insert_research_task(
                db,
                task_id="evidence-validation-task",
                work_item_id="evidence-item",
                work_item_revision=0,
                stage="validating_evidence",
                action="validate_evidence",
            )
            await db.execute(
                update(AgentTaskORM)
                .where(AgentTaskORM.task_id == "evidence-validation-task")
                .values(status="completed")
            )

        context = TaskExecutionContext(
            task_id="evidence-validation-task",
            conversation_id=None,
            workspace_id="evidence-ws",
            work_item_id="evidence-item",
            work_item_revision=0,
            stage="validating_evidence",
            action="validate_evidence",
            trigger_message_id=None,
            status="completed",
            checkpoint_revision=1,
            checkpoint={
                "operations": [
                    {
                        "name": "read_source",
                        "status": "succeeded",
                        "result": {
                            "data": {
                                "document_id": "paper-a",
                                "source_kind": "text_window",
                                "source_ref": "methods-1",
                                "source_version": "fp-paper-a",
                                "content": "Laser power was varied.",
                            }
                        },
                    },
                    {
                        "name": "propose_evidence_extraction",
                        "status": "succeeded",
                        "result": {
                            "data": {
                                "source_labels": {
                                    "methods": {
                                        "source_kind": "text_window",
                                        "source_ref": "methods-1",
                                    }
                                },
                                "extraction": {
                                    "extractions": [
                                        {
                                            "evidence_role": "direct_result",
                                            "changed_variables": [
                                                {
                                                    "name": "laser power",
                                                    "baseline_value": 100,
                                                    "target_value": 200,
                                                }
                                            ],
                                            "comparison": {
                                                "baseline_label": "A",
                                                "target_label": "B",
                                                "axis_names": ["laser power"],
                                                "comparable": True,
                                            },
                                            "reported_result": {
                                                "outcome": "porosity",
                                                "result_text": "Porosity decreased.",
                                                "direction": "decrease",
                                            },
                                            "attribution_scope": "isolated_effect",
                                            "resolution_status": "resolved",
                                            "confidence": 0.9,
                                        }
                                    ]
                                },
                            }
                        },
                    },
                ]
            },
            model_connection_id=None,
            messages=(),
        )
        service = ExperimentEvidenceService(
            WorkItemRepository(), PaperExperimentRepository()
        )
        await service.accept_evidence_output(context, "owner")

        async with evidence_work_item() as db:
            row = await db.scalar(
                select(WorkItemORM).where(WorkItemORM.work_item_id == "evidence-item")
            )
            assert row.current_stage == "comparing_results"
            assert row.revision == 1
            assert len(row.output_revision_ids) == 1
            revision_link = await db.scalar(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.work_item_id == "evidence-item",
                    ResearchWorkItemRevisionORM.revision_kind == "objective_evidence",
                )
            )
            assert revision_link is not None
            assert revision_link.role == "output"
            analysis = await db.scalar(
                select(ObjectiveAnalysisORM).where(
                    ObjectiveAnalysisORM.objective_id == objective.objective_id
                )
            )
            assert analysis.status == "succeeded"
            assert analysis.payload["started_at"] is not None
            assert len(analysis.payload["evidence_records"]) == 1

    asyncio.run(check())
