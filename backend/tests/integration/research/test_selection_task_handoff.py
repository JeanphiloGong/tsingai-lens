from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from research.controllers.work_item_routes import research_execution
from research.domain.paper_experiment import (
    ExperimentComparison,
    ExperimentMeasurementResult,
    ExperimentalVariant,
    ExperimentTestCondition,
    PaperExperimentRevision,
    SourceReference,
)
from research.domain.scientific_fact import ScientificVariable
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
    ObjectiveExperimentSelectionORM,
)
from infra.persistence.postgres.models.work_item import (
    ResearchWorkItemRevisionORM,
    WorkItemORM,
)
from infra.persistence.postgres.models.workspace import (
    DocumentORM,
    DocumentPreparationORM,
    WorkspaceORM,
)
from research.application.results.selection_materialization_service import (
    SelectionMaterializationService,
)
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
)
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from research.repositories.work_item_repository import WorkItemRepository


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_selection_task_materializes_and_replays(
    postgres_session_factory,
) -> None:
    now = datetime.now(UTC)
    source = SourceReference(
        document_id="selection-paper",
        source_fingerprint="f" * 64,
        source_kind="table",
        source_ref="table-1",
        quote="Tensile elongation was 12% without heat treatment and 18% after annealing.",
    )
    revision = PaperExperimentRevision(
        experiment_id="experiment-1",
        document_id="selection-paper",
        experiment_version=1,
        source_fingerprint="f" * 64,
        label="Heat treatment series",
        scope_description="Two heat treatment conditions",
        design_type="parallel",
        identity_status="identified",
        binding_status="bound",
        variants=(
            ExperimentalVariant("base", "Untreated", source_refs=(source,)),
            ExperimentalVariant("annealed", "Annealed", source_refs=(source,)),
        ),
        test_conditions=(
            ExperimentTestCondition("tensile", "Tensile test", source_refs=(source,)),
        ),
        measurements=(
            ExperimentMeasurementResult(
                measurement_key="elongation-base",
                outcome="elongation",
                variant_key="base",
                test_key="tensile",
                value=12,
                unit="%",
                source_refs=(source,),
                binding_source_refs=(source,),
                binding_status="direct",
            ),
            ExperimentMeasurementResult(
                measurement_key="elongation-annealed",
                outcome="elongation",
                variant_key="annealed",
                test_key="tensile",
                value=18,
                unit="%",
                source_refs=(source,),
                binding_source_refs=(source,),
                binding_status="direct",
            ),
        ),
        comparisons=(
            ExperimentComparison(
                comparison_key="heat-treatment-to-elongation",
                baseline_variant_key="base",
                target_variant_key="annealed",
                outcome="elongation",
                baseline_measurement_keys=("elongation-base",),
                target_measurement_keys=("elongation-annealed",),
                changed_variables=(
                    ScientificVariable(
                        name="heat treatment",
                        baseline_value="none",
                        target_value="annealing",
                    ),
                ),
                basis="reported",
                direction="increase",
                status="ready",
                source_refs=(source,),
                binding_source_refs=(source,),
                relation_status="direct",
            ),
        ),
        source_refs=(source,),
    )

    async with postgres_session_factory() as db, db.begin():
        db.add(
            WorkspaceORM(
                workspace_id="selection-workspace",
                owner_user_id="selection-owner",
                name="Selection",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            DocumentORM(
                document_id="selection-paper",
                workspace_id="selection-workspace",
                filename="paper.pdf",
                storage_key="selection-paper.pdf",
                sha256="a" * 64,
                media_type="application/pdf",
                status="ready",
                size_bytes=10,
                document_order=0,
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            DocumentPreparationORM(
                document_id="selection-paper",
                source_format="pdf",
                parser_name="fixture",
                parser_version="1",
                source_fingerprint="f" * 64,
                artifact_json={},
                profile_json={},
                paper_map_payload={},
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            ObjectiveResearchORM(
                workspace_id="selection-workspace",
                objective_id="objective-1",
                rank=1,
                origin="system_discovered",
                payload={
                    "workspace_id": "selection-workspace",
                    "objective_id": "objective-1",
                    "question": "How does heat treatment affect elongation?",
                    "variables": ["heat treatment"],
                    "outcomes": ["elongation"],
                    "active_analysis_version": 1,
                },
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ObjectiveAnalysisORM(
                workspace_id="selection-workspace",
                objective_id="objective-1",
                analysis_version=1,
                status="succeeded",
                payload={},
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            WorkItemORM(
                work_item_id="selection-work-item",
                workspace_id="selection-workspace",
                title="Select experiment results",
                kind="objective_research",
                status="active",
                current_stage="selecting_experiments",
                objective_id="objective-1",
                document_ids=["selection-paper"],
                input_revision_ids=[],
                output_revision_ids=[],
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        paper_revision = await PaperExperimentRepository().add_revision(
            db,
            revision,
            created_by="selection-owner",
        )
        db.add(
            ResearchWorkItemRevisionORM(
                work_item_id="selection-work-item",
                stage="reconstructing_experiments",
                revision_kind="paper_experiment",
                revision_id=str(paper_revision.revision_id),
                role="output",
            )
        )
        await db.flush()

        task_repository = AgentTaskRepository()
        await task_repository.insert_research_task(
            db,
            task_id="selection-task",
            work_item_id="selection-work-item",
            work_item_revision=0,
            stage="selecting_experiments",
            action="select_objective_experiments",
            user_id="selection-owner",
            initial_checkpoint={
                "research_state": {
                    "objective_snapshot": {"analysis_version": 1},
                    "paper_experiment_revisions": [
                        {
                            "experiment_key": "experiment-1",
                            "revision_id": paper_revision.revision_id,
                        }
                    ],
                }
            },
        )
        await db.execute(
            update(AgentTaskORM)
            .where(AgentTaskORM.task_id == "selection-task")
            .values(
                status="completed",
                checkpoint={
                    "research_state": {
                        "objective_snapshot": {"analysis_version": 1},
                        "paper_experiment_revisions": [
                            {
                                "experiment_key": "experiment-1",
                                "revision_id": paper_revision.revision_id,
                            }
                        ],
                    },
                    "operations": [
                        {
                            "operation_id": "selection-operation",
                            "task_id": "selection-task",
                            "name": "propose_objective_selection",
                            "arguments_digest": "a" * 64,
                            "status": "succeeded",
                            "arguments": {},
                            "decision_basis": "registry",
                            "tool_call_id": "selection-call",
                            "result": {
                                "status": "succeeded",
                                "data": {
                                    "status": "draft",
                                    "selections": [
                                        {
                                            "experiment_key": "experiment-1",
                                            "outcome": "elongation",
                                            "measurement_keys": [
                                                "elongation-base",
                                                "elongation-annealed",
                                            ],
                                            "comparison_keys": [
                                                "heat-treatment-to-elongation"
                                            ],
                                            "reason": "The comparison changes heat treatment and reports elongation.",
                                            "missing_context": [],
                                            "limitations": [
                                                "Only the reported treatment conditions are covered."
                                            ],
                                        }
                                    ],
                                },
                            },
                        }
                    ],
                },
            )
        )

    # The browser reconnects after Agent completion but before the handoff.
    assert await research_execution.create_task(
        work_item_id="selection-work-item",
        user_id="selection-owner",
        expected_revision=0,
    ) == ("selection-task", "completed")
    context = await AgentTaskRepository().load_for_execution(
        task_id="selection-task",
        user_id="selection-owner",
    )
    materializer = SelectionMaterializationService(
        work_items=WorkItemRepository(),
        selections=ObjectiveExperimentSelectionRepository(),
        paper_experiments=PaperExperimentRepository(),
    )
    selections = await materializer.materialize(
        context=context,
        user_id="selection-owner",
    )

    assert len(selections) == 1
    assert selections[0].limitations == (
        "Only the reported treatment conditions are covered.",
    )

    replayed = await materializer.materialize(
        context=context,
        user_id="selection-owner",
    )
    assert replayed == selections

    async with postgres_session_factory() as db:
        item = await db.scalar(
            select(WorkItemORM).where(WorkItemORM.work_item_id == "selection-work-item")
        )
        row = await db.scalar(
            select(ObjectiveExperimentSelectionORM).where(
                ObjectiveExperimentSelectionORM.selection_id
                == selections[0].selection_id
            )
        )
        links = tuple(
            await db.scalars(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.work_item_id == "selection-work-item",
                    ResearchWorkItemRevisionORM.revision_kind
                    == "objective_experiment_selection",
                )
            )
        )

    assert item is not None
    assert item.current_stage == "synthesizing_findings"
    assert item.revision == 1
    assert item.output_revision_ids == [selections[0].selection_id]
    assert row is not None
    assert row.limitations_json == [
        "Only the reported treatment conditions are covered."
    ]
    assert len(links) == 1
