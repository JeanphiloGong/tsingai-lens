from __future__ import annotations

from dataclasses import replace

from infra.persistence import database

import pytest
from domain.core import Finding
from domain.core.comparison_group import ComparisonGroup, ComparisonGroupMember
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from domain.core.paper_experiment import (
    ExperimentalVariant,
    ExperimentMeasurementResult,
    ExperimentTestCondition,
    PaperExperimentRevision,
)
from domain.core.scientific_fact import (
    ScientificContext,
)
from repositories.comparison_group_repository import (
    ComparisonGroupRepository,
)
from repositories.experiment_analysis_repository import (
    ExperimentAnalysisRepository,
    ExperimentAnalysisWrite,
)
from repositories.experiment_finding_repository import (
    ExperimentFindingRepository,
)
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepository,
)
from repositories.paper_experiment_repository import (
    PaperExperimentRepository,
)
from datetime import UTC, datetime
from infra.persistence.postgres.models.objective import ObjectiveAnalysisORM
from tests.support.postgres import seed_workspace, seed_objective

COLLECTION_ID = "workspace-experiments"
OBJECTIVE_ID = "objective-strength"
pytestmark = pytest.mark.anyio


@pytest.fixture
async def analysis(postgres_session_factory):
    await seed_workspace(postgres_session_factory, COLLECTION_ID, document_ids=("doc_a", "doc_b"))
    await seed_objective(postgres_session_factory, COLLECTION_ID, OBJECTIVE_ID)
    now = datetime.now(UTC)
    row = ObjectiveAnalysisORM(
        workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID,
        analysis_version=1, status="succeeded", payload={
            "workspace_id": COLLECTION_ID, "objective_id": OBJECTIVE_ID,
            "analysis_version": 1, "pipeline_version": "paper-experiment",
            "document_inputs": [{"document_id": "doc_a", "preparation_fingerprint": "fingerprint-doc_a"}, {"document_id": "doc_b", "preparation_fingerprint": "fingerprint-doc_b"}],
            "prompt_versions": {}, "total_document_count": 2,
            "scientific_record_source": "experiment_graph",
        }, created_at=now, updated_at=now,
    )
    async with postgres_session_factory.begin() as db:
        db.add(row)
    return row


def _revision(
    *,
    experiment_id: str,
    document_id: str,
    measurement_key: str,
    value: int,
) -> PaperExperimentRevision:
    return PaperExperimentRevision(
        experiment_id=experiment_id,
        document_id=document_id,
        experiment_version=int(1),
        source_fingerprint=f"fingerprint-{document_id}",
        label=f"{document_id} tensile series",
        scope_description="One reported tensile-strength condition.",
        design_type="observational",
        identity_status="identified",
        binding_status="bound",
        variants=(
            ExperimentalVariant(
                variant_key="reported-condition",
                variant_label="Reported condition",
                binding_status="direct",
            ),
        ),
        test_conditions=(
            ExperimentTestCondition(
                test_key="tensile", test_type="tensile test", binding_status="direct"
            ),
        ),
        measurements=(
            ExperimentMeasurementResult(
                measurement_key=measurement_key,
                outcome="tensile strength",
                variant_key="reported-condition",
                test_key="tensile",
                value=value,
                unit="MPa",
                binding_status="direct",
            ),
        ),
    )


def _selection(
    *,
    selection_id: str,
    experiment_id: str,
    measurement_key: str,
    analysis_version: int,
) -> ObjectiveExperimentSelection:
    return ObjectiveExperimentSelection(
        selection_id=selection_id,
        objective_id=OBJECTIVE_ID,
        analysis_version=analysis_version,
        experiment_id=experiment_id,
        experiment_version=1,
        outcome="tensile strength",
        measurement_keys=(measurement_key,),
    )


def _group(*, analysis_version: int) -> ComparisonGroup:
    return ComparisonGroup(
        group_id="strength-across-papers",
        objective_id=OBJECTIVE_ID,
        analysis_version=analysis_version,
        outcome="tensile strength",
        comparison_target="measurement",
        comparison_basis=("same reported outcome",),
        members=(
            ComparisonGroupMember(
                selection_id="selection-a",
                role="included",
                comparability="comparable",
                reason="Uses the same reported outcome.",
            ),
            ComparisonGroupMember(
                selection_id="selection-b",
                role="included",
                comparability="comparable",
                reason="Uses the same reported outcome.",
            ),
        ),
        status="comparable",
    )


def _finding(*, analysis_version: int, with_group: bool) -> Finding:
    return Finding(
        workspace_id=COLLECTION_ID or "",
        objective_id=OBJECTIVE_ID or "",
        analysis_version=analysis_version,
        finding_id="finding-strength-across-papers",
        statement="Both papers report higher tensile strength.",
        factors=("laser power",),
        outcome="tensile strength",
        direction="increase",
        assertion_strength="associative",
        attribution_scope='association_only',
        synthesis_status="agreement",
        certainty=0.735123,
        display_rank=0,
        mechanisms=(),
        scientific_context=ScientificContext(),
        limitations=(),
        selection_ids=("selection-a", "selection-b"),
        comparison_group_ids=tuple((['strength-across-papers'] if with_group else []) or ()),
    )


async def test_complete_analysis_graph_commits_once_and_is_idempotent(
    analysis,
) -> None:
    revision_a = _revision(
        experiment_id="experiment-a",
        document_id="doc_a",
        measurement_key="strength-a",
        value=900,
    )
    revision_a = replace(
        revision_a,
        measurements=tuple(
            replace(revision_a.measurements[0], measurement_key=key)
            for key in ("strength-A", "strength-a", "001")
        ),
    )
    revision_b = _revision(
        experiment_id="experiment-b",
        document_id="doc_b",
        measurement_key="strength-b",
        value=950,
    )
    selection_a = _selection(
        selection_id="selection-a",
        experiment_id="experiment-a",
        measurement_key="strength-a",
        analysis_version=analysis.analysis_version,
    )
    selection_a = replace(
        selection_a, measurement_keys=("strength-A", "strength-a", "001")
    )
    selection_b = _selection(
        selection_id="selection-b",
        experiment_id="experiment-b",
        measurement_key="strength-b",
        analysis_version=analysis.analysis_version,
    )
    graph = ExperimentAnalysisWrite(
        workspace_id=COLLECTION_ID,
        objective_id=OBJECTIVE_ID,
        analysis_version=analysis.analysis_version,
        revisions=(revision_a, revision_b),
        selections=(selection_a, selection_b),
        groups=(_group(analysis_version=analysis.analysis_version),),
        findings=(
            _finding(analysis_version=analysis.analysis_version, with_group=True),
        ),
        created_by="test-agent",
    )
    repository = ExperimentAnalysisRepository()

    async with database.AsyncSessionLocal() as db, db.begin():
        first = await repository.write_graph(db, graph)
    async with database.AsyncSessionLocal() as db, db.begin():
        second = await repository.write_graph(db, graph)

    assert second == first
    assert len(first.revisions) == 2
    assert first.selections == (selection_a, selection_b)
    assert first.groups == graph.groups
    assert first.findings == graph.findings


async def test_failed_cross_paper_finding_rolls_back_the_entire_analysis_graph(
    analysis,
) -> None:
    revision_a = _revision(
        experiment_id="experiment-a",
        document_id="doc_a",
        measurement_key="strength-a",
        value=900,
    )
    revision_b = _revision(
        experiment_id="experiment-b",
        document_id="doc_b",
        measurement_key="strength-b",
        value=950,
    )
    selection_a = _selection(
        selection_id="selection-a",
        experiment_id="experiment-a",
        measurement_key="strength-a",
        analysis_version=analysis.analysis_version,
    )
    selection_b = _selection(
        selection_id="selection-b",
        experiment_id="experiment-b",
        measurement_key="strength-b",
        analysis_version=analysis.analysis_version,
    )
    invalid_finding = _finding(
        analysis_version=analysis.analysis_version,
        with_group=False,
    )
    repository = ExperimentAnalysisRepository()

    with pytest.raises(ValueError, match="requires a comparison group"):
        async with database.AsyncSessionLocal() as db, db.begin():
            await repository.write_graph(db, ExperimentAnalysisWrite(workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID, analysis_version=analysis.analysis_version, revisions=(revision_a, revision_b), selections=(selection_a, selection_b), groups=(), findings=(invalid_finding,), created_by='test-agent'))

    experiments = PaperExperimentRepository()
    selections = ObjectiveExperimentSelectionRepository()
    groups = ComparisonGroupRepository()
    findings = ExperimentFindingRepository()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await experiments.read_latest_revision(db, 'experiment-a') is None
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await experiments.read_latest_revision(db, 'experiment-b') is None
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await selections.list_selections(db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version) == ()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await groups.list_groups(db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version) == ()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await findings.list_findings(db,
            COLLECTION_ID,
            OBJECTIVE_ID,
            analysis.analysis_version,
        ) == ()


async def test_caller_transaction_rolls_back_the_complete_analysis_graph(
    analysis,
) -> None:
    revision_a = _revision(
        experiment_id="experiment-a",
        document_id="doc_a",
        measurement_key="strength-a",
        value=900,
    )
    revision_b = _revision(
        experiment_id="experiment-b",
        document_id="doc_b",
        measurement_key="strength-b",
        value=950,
    )
    selection_a = _selection(
        selection_id="selection-a",
        experiment_id="experiment-a",
        measurement_key="strength-a",
        analysis_version=analysis.analysis_version,
    )
    selection_b = _selection(
        selection_id="selection-b",
        experiment_id="experiment-b",
        measurement_key="strength-b",
        analysis_version=analysis.analysis_version,
    )
    graph = ExperimentAnalysisWrite(
        workspace_id=COLLECTION_ID,
        objective_id=OBJECTIVE_ID,
        analysis_version=analysis.analysis_version,
        revisions=(revision_a, revision_b),
        selections=(selection_a, selection_b),
        groups=(_group(analysis_version=analysis.analysis_version),),
        findings=(
            _finding(analysis_version=analysis.analysis_version, with_group=True),
        ),
        created_by="test-agent",
    )
    repository = ExperimentAnalysisRepository()

    with pytest.raises(RuntimeError, match="objective publication failed"):
        async with database.AsyncSessionLocal() as db, db.begin():
            await repository.write_graph(db, graph)
            raise RuntimeError("objective publication failed")

    experiments = PaperExperimentRepository()
    selections = ObjectiveExperimentSelectionRepository()
    groups = ComparisonGroupRepository()
    findings = ExperimentFindingRepository()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await experiments.read_latest_revision(db, 'experiment-a') is None
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await experiments.read_latest_revision(db, 'experiment-b') is None
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await selections.list_selections(db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version) == ()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await groups.list_groups(db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version) == ()
    async with database.AsyncSessionLocal() as db, db.begin():
        assert await findings.list_findings(db,
            COLLECTION_ID,
            OBJECTIVE_ID,
            analysis.analysis_version,
        ) == ()


@pytest.mark.parametrize("with_group, message", [
    (False, "independent experiment"),
    (True, "included selections from multiple experiments"),
])
async def test_same_experiment_selections_cannot_publish_independent_support(
    analysis, with_group, message,
):
    revision = _revision(
        experiment_id="experiment-a", document_id="doc_a",
        measurement_key="strength-a", value=900,
    )
    first = _selection(
        selection_id="selection-a", experiment_id="experiment-a",
        measurement_key="strength-a", analysis_version=analysis.analysis_version,
    )
    graph = ExperimentAnalysisWrite(
        workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID,
        analysis_version=analysis.analysis_version, revisions=(revision,),
        selections=(first, replace(first, selection_id="selection-b")),
        groups=(_group(analysis_version=analysis.analysis_version),) if with_group else (),
        findings=(_finding(analysis_version=analysis.analysis_version, with_group=with_group),),
    )
    with pytest.raises(ValueError, match=message):
        async with database.AsyncSessionLocal() as db, db.begin():
            await ExperimentAnalysisRepository().write_graph(db, graph)
    async with database.AsyncSessionLocal() as db:
        assert await PaperExperimentRepository().read_latest_revision(db, "experiment-a") is None
        assert await ObjectiveExperimentSelectionRepository().list_selections(
            db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version,
        ) == ()
        assert await ComparisonGroupRepository().list_groups(
            db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version,
        ) == ()
        assert await ExperimentFindingRepository().list_findings(
            db, COLLECTION_ID, OBJECTIVE_ID, analysis.analysis_version,
        ) == ()


@pytest.mark.parametrize("postgres_sync_engine", ["20261206_0116"], indirect=True)
async def test_evidence_cutover_keeps_fixed_experiment_and_discards_excerpt_only_version(
    analysis, postgres_sync_engine,
):
    from alembic import command
    from alembic.config import Config
    from pathlib import Path
    from hashlib import sha1
    from domain.core.paper_experiment import SourceReference
    from infra.persistence.postgres.models.objective import ObjectiveResearchORM, ObjectiveExperimentPlanORM
    from infra.persistence.postgres.models.work_item import WorkItemORM, ResearchWorkItemRevisionORM
    from research.application.results.experiment_query_service import export_analysis_json
    from exceptions import ResourceNotFoundException

    revision = _revision(experiment_id="series-a", document_id="doc_a", measurement_key="strength", value=900)
    ref = SourceReference(document_id="doc_a", source_fingerprint="fingerprint-doc_a", source_kind="table", source_ref="table-2", quote="900 MPa")
    revision = replace(revision, source_refs=(ref,), measurements=(replace(revision.measurements[0], source_refs=(ref,)),))
    selection = _selection(selection_id="selection-a", experiment_id="series-a", measurement_key="strength", analysis_version=1)
    graph = ExperimentAnalysisWrite(
        workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID, analysis_version=1,
        revisions=(revision,), selections=(selection,), groups=(), findings=(), created_by="expert",
    )
    old_id = "experiment-evidence-" + sha1(b"selection-a\x1fmeasurement\x1fstrength").hexdigest()[:24]
    async with database.AsyncSessionLocal.begin() as db:
        stored = await ExperimentAnalysisRepository().write_graph(db, graph)
        revision_id = str(stored.revisions[0].revision_id)
        obj = await db.get(ObjectiveResearchORM, (COLLECTION_ID, OBJECTIVE_ID))
        obj.payload = {**obj.payload, "active_analysis_version": 2, "published_analysis_version": 2}
        row = await db.get(ObjectiveAnalysisORM, (COLLECTION_ID, OBJECTIVE_ID, 1))
        row.payload = {**row.payload, "scientific_record_source": "authored_snapshot", "findings": [], "evidence_records": [{"evidence_id": old_id}]}
        db.add(ObjectiveAnalysisORM(
            workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID, analysis_version=2,
            status="succeeded", payload={"scientific_record_source": "legacy_snapshot", "evidence_records": [{"excerpt": "higher strength"}]},
            updated_at=row.updated_at, created_at=row.created_at,
        ))
        for wid in ("has-experiment", "excerpt-only"):
            db.add(WorkItemORM(
                work_item_id=wid, workspace_id=COLLECTION_ID, title=wid, kind="objective_research",
                status="blocked", blocked_reason="research_evidence_insufficient", current_stage="validating_evidence",
                objective_id=OBJECTIVE_ID, document_ids=["doc_a"], output_revision_ids=[revision_id, "old"] if wid == "has-experiment" else [],
            ))
        await db.flush()
        for kind, value in (("paper_experiment", revision_id), ("objective_evidence", "old")):
            db.add(ResearchWorkItemRevisionORM(work_item_id="has-experiment", stage="reconstructing_experiments",
                                               revision_kind=kind, revision_id=value, role="output"))
        db.add(ObjectiveExperimentPlanORM(
            plan_id="plan", workspace_id=COLLECTION_ID, objective_id=OBJECTIVE_ID, title="Validation", content="Repeat tensile tests.",
            status="ready_for_review", source_links=[], metadata_json={"source": "manual"},
            structured_plan={"variables": [{"basis": "literature_derived", "basis_evidence_ids": [k]} for k in (old_id, "excerpt-only")]},
            created_at=row.created_at, updated_at=row.updated_at,
        ))
    with postgres_sync_engine.begin() as connection:
        config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "20261207_0117")

    async with database.AsyncSessionLocal() as db:
        objective = await db.get(ObjectiveResearchORM, (COLLECTION_ID, OBJECTIVE_ID))
        assert objective.payload["active_analysis_version"] == objective.payload["published_analysis_version"] == 1
        old = await db.get(ObjectiveAnalysisORM, (COLLECTION_ID, OBJECTIVE_ID, 2))
        assert old is None
        kept = await db.get(ObjectiveAnalysisORM, (COLLECTION_ID, OBJECTIVE_ID, 1))
        assert "evidence_records" not in kept.payload and "findings" not in kept.payload
        assert kept.payload["scientific_record_source"] == "experiment_graph"
        item = await db.get(WorkItemORM, "has-experiment")
        assert (item.current_stage, item.status, item.output_revision_ids) == ("selecting_experiments", "active", [revision_id])
        assert (await db.get(WorkItemORM, "excerpt-only")).current_stage == "reconstructing_experiments"
        plan = await db.get(ObjectiveExperimentPlanORM, "plan")
        assert plan.status == "draft"
        assert plan.structured_plan["variables"] == [
            {"basis": "literature_derived", "basis_selection_ids": ["selection-a"]},
            {"basis": "expert_selection_required", "basis_selection_ids": []},
        ]
    exported = await export_analysis_json(COLLECTION_ID, OBJECTIVE_ID, 1, user_id="user-1")
    assert exported["selections"][0]["experiment_version"] == 1
    assert exported["experiments"][0]["measurements"][0]["source_refs"][0]["source_ref"] == "table-2"
    with pytest.raises(ResourceNotFoundException):
        await export_analysis_json(COLLECTION_ID, OBJECTIVE_ID, 2, user_id="user-1")
