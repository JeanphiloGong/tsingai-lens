from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from hashlib import sha256
import json

import pytest
from sqlalchemy import select, update

from document.domain.source import SourceBlock, SourceDocument
from document.repositories.source_repository import SourceRepo
from exceptions import RequestInvalidException, ResourceConflictException
from research.repositories.objective_repository import ObjectiveRepo
from research.application.results.experiment_query_service import export_analysis_json
from agent_core.repositories.agent_task_repository import AgentTaskRepository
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
from research.application.results.finding_synthesis_materialization_service import (
    FindingSynthesisMaterializationService,
)
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
)
from research.repositories.work_item_repository import WorkItemRepository
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from research.repositories.comparison_group_repository import ComparisonGroupRepository
from research.repositories.experiment_finding_repository import ExperimentFindingRepository
from research.repositories.paper_experiment_repository import PaperExperimentRepository


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _revision(*, document_id: str, source: SourceReference, suffix: str, direction: str) -> PaperExperimentRevision:
    return PaperExperimentRevision(
        experiment_id=f"experiment-{suffix}",
        document_id=document_id,
        experiment_version=1,
        source_fingerprint=source.source_fingerprint,
        label=f"Laser power series {suffix}",
        scope_description="Two laser power conditions",
        design_type="parallel",
        identity_status="identified",
        binding_status="bound",
        variants=(
            ExperimentalVariant("base", "200 W", source_refs=(source,)),
            ExperimentalVariant("target", "250 W", source_refs=(source,)),
        ),
        test_conditions=(ExperimentTestCondition("density", "density", source_refs=(source,)),),
        measurements=(
            ExperimentMeasurementResult(
                measurement_key=f"porosity-base-{suffix}",
                outcome="porosity",
                variant_key="base",
                test_key="density",
                value=1.8,
                unit="%",
                source_refs=(source,),
                binding_source_refs=(source,),
                binding_status="direct",
            ),
            ExperimentMeasurementResult(
                measurement_key=f"porosity-target-{suffix}",
                outcome="porosity",
                variant_key="target",
                test_key="density",
                value=1.2,
                unit="%",
                source_refs=(source,),
                binding_source_refs=(source,),
                binding_status="direct",
            ),
        ),
        comparisons=(
            ExperimentComparison(
                comparison_key=f"laser-power-porosity-{suffix}",
                baseline_variant_key="base",
                target_variant_key="target",
                outcome="porosity",
                baseline_measurement_keys=(f"porosity-base-{suffix}",),
                target_measurement_keys=(f"porosity-target-{suffix}",),
                changed_variables=(
                    ScientificVariable(
                        name="laser power",
                        baseline_value="200 W",
                        target_value="250 W",
                    ),
                ),
                direction=direction,
                status="ready",
                source_refs=(source,),
                binding_source_refs=(source,),
                relation_status="direct",
            ),
        ),
        source_refs=(source,),
    )


@pytest.mark.parametrize("status", ["agreement", "insufficient_confirmation"])
async def test_finding_task_materializes_and_replays(
    postgres_session_factory, status,
) -> None:
    now = datetime.now(UTC)
    sources = {
        suffix: SourceReference(
            document_id=f"finding-paper-{suffix}",
            source_fingerprint=f"{suffix}" * 64,
            source_kind="text_window",
            source_ref=f"table-{suffix}",
            quote="Laser power increased and porosity decreased.",
        )
        for suffix in ("a", "b")
    }
    revisions = {
        suffix: _revision(
            document_id=f"finding-paper-{suffix}",
            source=sources[suffix],
            suffix=suffix,
            direction="decrease",
        )
        for suffix in ("a", "b")
    }

    async with postgres_session_factory() as db, db.begin():
        db.add(
            WorkspaceORM(
                workspace_id="finding-workspace",
                owner_user_id="finding-owner",
                name="Finding",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        batches = []
        snapshot = dict(
            objective_id="objective-1",
            question="How does laser power affect porosity?",
            variables=["laser power"],
            outcomes=["porosity"],
        )
        for suffix in ("a", "b"):
            document_id = f"finding-paper-{suffix}"
            db.add(
                DocumentORM(
                    document_id=document_id,
                    workspace_id="finding-workspace",
                    filename=f"{document_id}.pdf",
                    storage_key=f"{document_id}.pdf",
                    sha256=f"{suffix}" * 64,
                    media_type="application/pdf",
                    status="ready",
                    size_bytes=10,
                    document_order=0 if suffix == "a" else 1,
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.flush()
            db.add(
                DocumentPreparationORM(
                    document_id=document_id,
                    source_format="pdf",
                    parser_name="fixture",
                    parser_version="1",
                    status="ready",
                    preparation_fingerprint=sources[suffix].source_fingerprint,
                    source_fingerprint=sources[suffix].source_fingerprint,
                    artifact_json={},
                    profile_json={},
                    paper_map_payload={},
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.flush()
            ref = sources[suffix]
            await SourceRepo.replace_document(
                "finding-workspace",
                SourceDocument(
                    document_id=document_id,
                    document_order=len(batches),
                    title="Power",
                    text=ref.quote,
                    metadata={"source_fingerprint": ref.source_fingerprint},
                    blocks=(
                        SourceBlock(ref.source_ref, document_id, "paragraph", ref.quote, 0),
                    ),
                ),
                db=db,
            )
            batches.append(
                dict(
                    document_id=document_id,
                    experiments=[{"label": revisions[suffix].label}],
                    draft={"source_labels": ["S001"]},
                    source_labels={"S001": asdict(ref)},
                    source_version=ref.source_fingerprint,
                    source_fingerprint=ref.source_fingerprint,
                    read_digests={"S001": sha256(ref.quote.encode()).hexdigest()},
                )
            )
        db.add(
            ObjectiveResearchORM(
                workspace_id="finding-workspace",
                objective_id="objective-1",
                rank=1,
                origin="system_discovered",
                payload={
                    "workspace_id": "finding-workspace",
                    "objective_id": "objective-1",
                    "question": "How does laser power affect porosity?",
                    "variables": ["laser power"],
                    "outcomes": ["porosity"],
                    "active_analysis_version": 1,
                },
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ObjectiveAnalysisORM(
                workspace_id="finding-workspace",
                objective_id="objective-1",
                analysis_version=1,
                status="running",
                payload={
                    "workspace_id": "finding-workspace",
                    "objective_id": "objective-1",
                    "analysis_version": 1,
                    "analysis_contract_version": "research-work-item.v1",
                    "work_item_id": "finding-work-item",
                    "phase": "selection_ready",
                    "document_inputs": [
                        {
                            "document_id": ref.document_id,
                            "preparation_fingerprint": ref.source_fingerprint,
                        }
                        for ref in sources.values()
                    ],
                    "total_document_count": 2,
                },
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            WorkItemORM(
                work_item_id="finding-work-item",
                workspace_id="finding-workspace",
                title="Synthesize findings",
                kind="objective_research",
                status="active",
                current_stage="defining_scope",
                objective_id="objective-1",
                document_ids=["finding-paper-a", "finding-paper-b"],
                input_revision_ids=[],
                output_revision_ids=[],
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        paper_repository = PaperExperimentRepository()
        selection_repository = ObjectiveExperimentSelectionRepository()
        revision_ids = []
        selections: list[ObjectiveExperimentSelection] = []
        for suffix in ("a", "b"):
            stored = await paper_repository.add_revision(
                db,
                revisions[suffix],
                created_by="finding-owner",
            )
            revision_ids.append(("paper_experiment", str(stored.revision_id)))
            selection = ObjectiveExperimentSelection(
                selection_id=f"selection-{suffix}",
                objective_id="objective-1",
                analysis_version=1,
                experiment_id=revisions[suffix].experiment_id,
                experiment_version=1,
                outcome="porosity",
                measurement_keys=(
                    f"porosity-base-{suffix}",
                    f"porosity-target-{suffix}",
                ),
                comparison_keys=(f"laser-power-porosity-{suffix}",),
                reasons=("The comparison answers the Objective.",),
            )
            await selection_repository.add_selection(
                db,
                "finding-workspace",
                selection,
                revision_id=stored.revision_id,
            )
            selections.append(selection)

        task_repository = AgentTaskRepository()
        work_items = WorkItemRepository()
        reconstruction = dict(
            research_state=dict(
                document_ids=[ref.document_id for ref in sources.values()],
                objective_snapshot=dict(
                    snapshot, material_scope=[], constraints=[], requested_comparator=None
                ),
            ),
            paper_experiment_drafts=batches,
        )
        for revision, stage, action, checkpoint, outputs, next_stage in (
            (
                0,
                "defining_scope",
                "reconstruct_experiments",
                reconstruction,
                revision_ids,
                "selecting_experiments",
            ),
            (
                1,
                "selecting_experiments",
                "select_objective_experiments",
                {},
                [("objective_experiment_selection", s.selection_id) for s in selections],
                "synthesizing_findings",
            ),
        ):
            await task_repository.insert_research_task(
                db,
                task_id=action,
                work_item_id="finding-work-item",
                work_item_revision=revision,
                stage=stage,
                action=action,
                user_id="finding-owner",
                initial_checkpoint=checkpoint,
            )
            await db.flush()
            await db.execute(
                update(AgentTaskORM)
                .where(AgentTaskORM.task_id == action)
                .values(status="completed")
            )
            await work_items.commit_task_revisions(
                db,
                work_item_id="finding-work-item",
                user_id="finding-owner",
                task_id=action,
                expected_revision=revision,
                revision_ids=tuple(outputs),
                next_stage=next_stage,
            )

        await task_repository.insert_research_task(
            db,
            task_id="finding-task",
            work_item_id="finding-work-item",
            work_item_revision=2,
            stage="synthesizing_findings",
            action="synthesize_findings",
            user_id="finding-owner",
            initial_checkpoint={
                "research_state": {
                    "objective_snapshot": {"analysis_version": 1},
                    "finding_selection_refs": [
                        {
                            "selection_key": f"selection-{index}",
                            "selection_id": selection.selection_id,
                        }
                        for index, selection in enumerate(selections, start=1)
                    ],
                }
            },
        )
        await db.flush()
        proposal = {
            "syntheses": [
                dict(
                    selection_keys=["selection-1", "selection-2"],
                    statement="Higher laser power was associated with lower porosity.",
                    attribution_scope="association_only",
                    synthesis_status=status,
                    certainty=0.8,
                    limitations=["The comparison covers the reported power range."],
                )
            ]
        }
        digest = sha256(
            json.dumps(
                proposal, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        await db.execute(
            update(AgentTaskORM)
            .where(AgentTaskORM.task_id == "finding-task")
            .values(
                status="completed",
                checkpoint={
                    "research_state": {
                        "objective_snapshot": dict(snapshot, analysis_version=1),
                        "finding_selection_refs": [
                            {
                                "selection_key": f"selection-{index}",
                                "selection_id": selection.selection_id,
                            }
                            for index, selection in enumerate(selections, start=1)
                        ],
                    },
                    "operations": [
                        {
                            "operation_id": "finding-operation",
                            "task_id": "finding-task",
                            "name": "propose_finding_synthesis",
                            "arguments_digest": "a" * 64,
                            "status": "succeeded",
                            "arguments": {},
                            "decision_basis": "registry",
                            "tool_call_id": "finding-call",
                            "result": {
                                "status": "succeeded",
                                "data": dict(proposal, status="draft", proposal_digest=digest),
                            },
                        }
                    ],
                },
            )
        )

    context = await AgentTaskRepository().load_for_execution(
        task_id="finding-task",
        user_id="finding-owner",
    )
    materializer = FindingSynthesisMaterializationService(
        work_items=WorkItemRepository(),
        selections=ObjectiveExperimentSelectionRepository(),
        paper_experiments=PaperExperimentRepository(),
        groups=ComparisonGroupRepository(),
        findings=ExperimentFindingRepository(),
    )
    # Simulate a newer active analysis winning the race before the callback.
    async with postgres_session_factory.begin() as db:
        objective = await db.get(ObjectiveResearchORM, ("finding-workspace", "objective-1"))
        objective.payload = {**objective.payload, "active_analysis_version": 2}
    with pytest.raises(ResourceConflictException):
        await materializer.materialize(context=context, user_id="finding-owner")
    async with postgres_session_factory.begin() as db:
        objective = await db.get(ObjectiveResearchORM, ("finding-workspace", "objective-1"))
        assert objective.payload.get("published_analysis_version") is None
        item = await db.get(WorkItemORM, "finding-work-item")
        assert (item.current_stage, item.revision) == ("synthesizing_findings", 2)
        objective.payload = {**objective.payload, "active_analysis_version": 1}

    modified = deepcopy(context.checkpoint)
    modified["operations"][0]["result"]["data"]["syntheses"][0][
        "statement"
    ] = "Changed after validation"
    with pytest.raises(RequestInvalidException) as rejected:
        await materializer.materialize(
            context=replace(context, checkpoint=modified), user_id="finding-owner"
        )
    assert rejected.value.data["code"] == "research_finding_proposal_invalid"
    async with postgres_session_factory() as db:
        assert (await db.get(WorkItemORM, "finding-work-item")).revision == 2
        assert (
            await db.get(ObjectiveResearchORM, ("finding-workspace", "objective-1"))
        ).payload.get("published_analysis_version") is None

    findings = await materializer.materialize(
        context=context,
        user_id="finding-owner",
    )

    if status == "insufficient_confirmation":
        assert findings == ()
        assert await materializer.materialize(context=context, user_id="finding-owner") == ()
        assert await ObjectiveRepo.read_published_analysis("finding-workspace", "objective-1") is None
        async with postgres_session_factory() as db:
            analysis = await db.get(ObjectiveAnalysisORM, ("finding-workspace", "objective-1", 1))
            assert analysis.payload["abstentions"][0]["selection_ids"] == ["selection-a", "selection-b"]
        return

    assert len(findings) == 1
    assert findings[0].factors == ("laser power",)
    assert findings[0].outcome == "porosity"
    assert findings[0].direction == "decrease"
    assert findings[0].comparison_group_ids

    replayed = await materializer.materialize(
        context=context,
        user_id="finding-owner",
    )
    assert replayed == findings

    async with postgres_session_factory() as db:
        item = await db.scalar(
            select(WorkItemORM).where(
                WorkItemORM.work_item_id == "finding-work-item"
            )
        )
        group_links = tuple(
            await db.scalars(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.work_item_id
                    == "finding-work-item",
                    ResearchWorkItemRevisionORM.revision_kind
                    == "comparison_group",
                )
            )
        )
        finding_links = tuple(
            await db.scalars(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.work_item_id
                    == "finding-work-item",
                    ResearchWorkItemRevisionORM.revision_kind == "finding",
                )
            )
        )

    assert item is not None
    assert item.status == "completed"
    assert item.current_stage == "completed"
    assert item.revision == 3
    assert len(group_links) == 1
    assert len(finding_links) == 1

    with pytest.raises(ResourceConflictException):
        await materializer.materialize(context=replace(context, task_id="another-task"),
                                       user_id="finding-owner")

    # A failed later analysis must not replace the graph opened by the page.
    async with postgres_session_factory.begin() as db:
        objective = await db.get(ObjectiveResearchORM, ("finding-workspace", "objective-1"))
        objective.payload = {**objective.payload, "active_analysis_version": 2}
        first = await db.get(ObjectiveAnalysisORM, ("finding-workspace", "objective-1", 1))
        db.add(ObjectiveAnalysisORM(
            workspace_id=first.workspace_id, objective_id=first.objective_id,
            analysis_version=2, status="failed", created_at=now, updated_at=now,
            payload={**first.payload, "analysis_version": 2, "status": "failed",
                     "error_message": "Extraction failed"},
        ))
    published = await ObjectiveRepo.read_published_analysis("finding-workspace", "objective-1")
    assert published.analysis_version == 1
    projection = await export_analysis_json("finding-workspace", "objective-1", 1,
                                            user_id="finding-owner")
    assert projection["findings"][0]["selection_ids"] == ["selection-a", "selection-b"]
    assert {r["source_refs"][0]["source_ref"] for r in projection["experiments"]} == {
        "table-a", "table-b",
    }
