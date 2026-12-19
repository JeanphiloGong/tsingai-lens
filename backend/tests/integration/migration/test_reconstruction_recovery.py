"""Recover a paper's historical source links only from its own successful reads."""

import asyncio
from copy import deepcopy

import pytest
from sqlalchemy import event, select

from exceptions import RequestInvalidException, ResourceConflictException
from infra.persistence.postgres.models.chat import AgentOperationORM, AgentTaskORM
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM, ObjectiveExperimentSelectionORM, ObjectiveResearchORM,
)
from infra.persistence.postgres.models.paper_experiment import PaperExperimentORM
from infra.persistence.postgres.models.work_item import ResearchWorkItemRevisionORM, WorkItemORM
from infra.persistence.postgres.models.workspace import DocumentPreparationORM, WorkspaceORM
from research.discovery.domain.objective import build_research_objective_id
from research.repositories.paper_experiment_repository import PaperExperimentRepository
from scripts.recover_reconstruction import RecoveryConflict, restore_reconstruction
from tests.integration.research import test_objective_evidence_gap as evidence
from tests.support.postgres import seed_objective

pytestmark = pytest.mark.anyio
study = evidence.study


@pytest.fixture
async def blocked(study):
    client, factory, stage, calls, owner = study
    await evidence.source(factory)
    async with factory.begin() as db:
        obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
        oid = build_research_objective_id(**{
            k: obj.payload[k] for k in (
                "question", "material_scope", "variables", "outcomes", "mechanisms",
                "constraints", "requested_comparator",
            )
        })
        (await db.get(WorkspaceORM, "lab")).discovery_objective_ids = [oid]
        obj.objective_id = oid
        obj.payload = dict(obj.payload, objective_id=oid)
        db.add(WorkItemORM(
            work_item_id="intake", kind="workspace_analysis", title="Review the paper",
            workspace_id="lab", document_ids=["paper"], status="active",
            current_stage="objectives_created", output_revision_ids=[oid, "other"],
        ))
        await db.flush()
        item = await db.get(WorkItemORM, "item")
        item.objective_id, item.parent_work_item_id = oid, "intake"
    await seed_objective(factory, "lab", "other")
    draft = dict(
        document_id="paper", objective_id="other",
        experiments=[dict(
            label="Simulation", scope_description="Abstract", source_labels=["S001"],
            measurements=[dict(
                measurement_key="stress", outcome="残余应力", result_kind="simulated",
                result_text=evidence.OBS[0], source_labels=["S001"],
            )],
        )],
    )
    first, ops = await stage(0, ("get_workspace_context", {}), evidence.READ,
                             ("propose_paper_experiment_draft", draft))
    assert [op["status"] for op in ops] == ["succeeded"] * 3
    last, _ = await stage(1, ("propose_objective_selection", dict(
        selections=[], coverage=[dict(
            document_id="paper", status="incomplete", reason="Only the abstract is available",
            observations=[dict(source_label="abstract", statement=evidence.OBS[0], limitations=["Abstract"])],
        )],
    )))
    # Reproduce the pre-v2 storage shape, including the frozen empty reference list.
    async with factory.begin() as db:
        analysis = await db.get(ObjectiveAnalysisORM, ("lab", oid, 1))
        analysis.payload = dict(analysis.payload, analysis_contract_version="research-work-item.v1")
        del analysis.payload["objective_snapshot"]
        row = await db.get(AgentTaskORM, first)
        original = deepcopy(row.checkpoint)
        del original["research_state"]
        proposal = original["operations"][-1]
        result = proposal["result"]["data"]
        del result["source_version"], result["read_digests"]
        (await db.get(AgentOperationORM, proposal["operation_id"])).result = proposal["result"]
        row.checkpoint = original
        attempt = await db.get(AgentTaskORM, last)
        saved = deepcopy(attempt.checkpoint)
        state = saved["research_state"]
        del state["proposal_version"], state["document_inputs"]
        del state["objective_snapshot"]["material_scope"], state["objective_snapshot"]["requested_comparator"]
        revision, = state["paper_experiment_revisions"]
        revision["revision"]["source_refs"] = []
        attempt.checkpoint = saved
        paper = await db.get(PaperExperimentORM, revision["revision_id"])
        paper.source_refs_json = []
        assert (await db.get(WorkItemORM, "item")).blocked_reason == "research_selection_reference_invalid"
    return factory, dict(workspace_id="lab", work_item_id="item", screening_task_id=last), first, oid


async def test_review_and_recovery_are_repeatable(blocked, study):
    factory, args, first, oid = blocked
    client, _, _, calls, owner = study
    before = list(calls)
    async with factory() as db:
        read_only = []
        @event.listens_for(db.sync_session, "after_begin")
        def check_mode(session, transaction, connection):
            read_only.append(connection.exec_driver_sql("SHOW transaction_read_only").scalar_one())

        plan = await restore_reconstruction(db, **args)
        assert read_only == ["on"]
    assert plan["missing_scope"] and plan["missing_references"] == 1 and not plan["applied"]
    paper, = plan["papers"]
    assert paper["draft_objective_id"] == "other" and paper["different_draft_objective"]
    assert paper["read_labels"] == paper["experiment_refs"] == 1
    async with factory() as db:
        original = (await db.get(AgentTaskORM, first)).checkpoint
        assert "research_state" not in original
        frozen = (await db.get(AgentTaskORM, args["screening_task_id"])).checkpoint
        analysis = (await db.get(ObjectiveAnalysisORM, ("lab", oid, 1))).payload
        repo = PaperExperimentRepository()
        prior = (await repo.read_revision_by_id(db, paper["revision_id"])).revision
        assert not prior.source_refs

    async def apply():
        async with factory() as db:
            return await restore_reconstruction(db, **args, apply_digest=plan["review_digest"])

    results = [*await asyncio.gather(apply(), apply()), await apply()]
    assert sum(r["missing_references"] for r in results) == sum(r["missing_scope"] for r in results) == 1
    assert all(r["applied"] and r["review_digest"] == plan["review_digest"] for r in results)
    async with factory() as db:
        restored = (await db.get(AgentTaskORM, first)).checkpoint
        state = restored.pop("research_state")
        assert state["document_ids"] == ["paper"] and state["objective_snapshot"]["objective_id"] == oid
        assert restored == original
        assert (await db.get(AgentTaskORM, args["screening_task_id"])).checkpoint == frozen
        assert (await db.get(ObjectiveAnalysisORM, ("lab", oid, 1))).payload == analysis
        current = (await repo.read_revision_by_id(db, paper["revision_id"])).revision
        assert current.source_refs == current.measurements[0].source_refs
        assert current.measurements == prior.measurements and current.binding_status == prior.binding_status
        for op in original["operations"]:
            assert (await db.get(AgentOperationORM, op["operation_id"])).result == op["result"]
    result = (await client.post(evidence.ITEM + "/tasks", json=dict(
        expected_revision=1, retry_task_id=args["screening_task_id"],
    ))).json()
    assert result["data"]["status"] == "accepted" and calls == before
    async with factory() as db:
        assert (await db.get(ObjectiveAnalysisORM, ("lab", oid, 1))).payload["error_code"] == "research_analysis_superseded"
        assert (await db.get(ObjectiveAnalysisORM, ("lab", oid, 2))).status == "running"


@pytest.mark.parametrize("case,reason", [
    ("digest", "review_digest_changed"), ("changed", "review_digest_changed"),
    ("operation", "operation_conflict"), ("context", "unverified_draft_context"),
    ("parent", "ambiguous_parent_scope"), ("snapshot", "screening_snapshot_conflict"),
    ("draft", "draft_digest_conflict"), ("failed_read", "research_selection_reference_invalid"),
    ("stale", "prepared_document_input_stale"), ("receipt", "prepared_document_input_stale"),
    ("scope", "existing_scope_conflict"), ("reference", "existing_reference_conflict"),
    ("shared", "shared_experiment_revision"), ("selected", "experiment_already_selected"),
    ("wrong_attempt", "screening_attempt_changed"), ("published", "unexpected_publication"),
    ("flush", "rollback"),
])
async def test_conflicts_and_flush_failure_leave_no_partial_recovery(blocked, case, reason):
    factory, args, first, oid = blocked
    async with factory() as db:
        plan = await restore_reconstruction(db, **args)
    digest = plan["review_digest"]
    paper_id = plan["papers"][0]["revision_id"]
    async with factory.begin() as db:
        row = await db.get(AgentTaskORM, first)
        original = deepcopy(row.checkpoint)
        context, read, draft = original["operations"]
        experiment = await db.get(PaperExperimentORM, paper_id)
        if case == "digest":
            digest = "0" * 64
        elif case == "changed":
            original["messages"] = []
        elif case == "operation":
            (await db.get(AgentOperationORM, read["operation_id"])).arguments_digest = "0" * 64
        elif case == "context":
            context["result"]["data"]["objectives"] = [
                x for x in context["result"]["data"]["objectives"] if x["objective_id"] == oid
            ]
        elif case == "parent":
            (await db.get(WorkItemORM, "intake")).document_ids = []
        elif case == "snapshot":
            attempt = await db.get(AgentTaskORM, args["screening_task_id"])
            changed = deepcopy(attempt.checkpoint)
            changed["research_state"]["objective_snapshot"]["question"] = "Different question"
            attempt.checkpoint = changed
        elif case == "draft":
            draft["result"]["data"]["draft_digest"] = "0" * 64
        elif case == "failed_read":
            read["status"] = read["result"]["status"] = "failed"
            (await db.get(AgentOperationORM, read["operation_id"])).status = "failed"
        elif case == "stale":
            (await db.get(DocumentPreparationORM, "paper")).preparation_fingerprint = "changed"
        elif case == "receipt":
            read["result"]["data"]["source_digest"] = "0" * 64
        elif case == "scope":
            original["research_state"] = {"document_ids": ["other"]}
        elif case == "reference":
            experiment.source_refs_json = [dict(document_id="paper", source_kind="text_window",
                                                source_ref="other", source_fingerprint="f" * 64, quote="Other")]
        elif case == "shared":
            db.add(ResearchWorkItemRevisionORM(work_item_id="intake", stage="defining_scope",
                   revision_kind="paper_experiment", revision_id=str(paper_id), role="input"))
        elif case == "selected":
            db.add(ObjectiveExperimentSelectionORM(
                selection_id="prior", workspace_id="lab", objective_id=oid, analysis_version=1,
                experiment_id=experiment.experiment_id, experiment_version=experiment.experiment_version,
                revision_id=paper_id, outcome="stress", missing_context_json=[], reasons_json=[], limitations_json=[],
            ))
        elif case == "wrong_attempt":
            args["screening_task_id"] = first
        elif case == "published":
            obj = await db.get(ObjectiveResearchORM, ("lab", oid))
            obj.payload = dict(obj.payload, published_analysis_version=1)
        if case in {"context", "failed_read", "receipt", "draft"}:
            for op in original["operations"]:
                (await db.get(AgentOperationORM, op["operation_id"])).result = op["result"]
        row.checkpoint = original
        refs = deepcopy(experiment.source_refs_json)
    async with factory() as db:
        if case == "flush":
            @event.listens_for(db.sync_session, "after_flush")
            def fail(session, context):
                raise RuntimeError("rollback")
        with pytest.raises((RecoveryConflict, ResourceConflictException, RequestInvalidException, RuntimeError)) as exc:
            await restore_reconstruction(db, **args, apply_digest=digest)
        assert (getattr(exc.value, "data", None) or {}).get("code", str(exc.value)) == reason
    async with factory() as db:
        assert (await db.get(AgentTaskORM, first)).checkpoint == original
        assert (await db.get(PaperExperimentORM, paper_id)).source_refs_json == refs
        assert (await db.get(WorkItemORM, "item")).revision == 1
        assert (await db.get(ObjectiveAnalysisORM, ("lab", oid, 1))).status == "running"
        assert await db.scalar(select(ObjectiveAnalysisORM).where(ObjectiveAnalysisORM.analysis_version == 2)) is None
