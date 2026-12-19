"""Work Item handoff tests. Literature excerpts are teaching summaries, not original PDFs."""

from hashlib import sha256

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from agent_core.runtime.model import ModelToolCall, ModelTurn
from agent_core.runtime.task_execution import AgentTaskExecution
from document.domain.source import SourceBlock, SourceDocument
from document.repositories.source_repository import SourceRepo
from infra.identity.client import SESSION_COOKIE_NAME
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
)
from infra.persistence.postgres.models.work_item import WorkItemORM, ResearchWorkItemRevisionORM
from infra.persistence.postgres.models.workspace import DocumentPreparationORM
from main import app
from tests.support.postgres import seed_objective, seed_workspace

pytestmark = pytest.mark.anyio
ITEM = "/api/v1/research-work-items/item"
OBJ = "/api/v1/workspaces/lab/objectives/question"
OBS = ["扫描策略改变残余应力分布", "最大应力分量沿扫描矢量方向产生", "热历史与残余应力分布有关"]
TEXT = "模拟研究摘要。" + "。".join(OBS) + "。"
READ = (
    "read_source",
    dict(document_id="paper", source_kind="text_window", source_ref="abstract"),
)


@pytest.fixture
async def study(postgres_session_factory, identity_subjects, monkeypatch):
    factory = postgres_session_factory
    session = await identity_subjects.issue_session(email="owner@example.test")
    owner = session["user"]["user_id"]
    await seed_workspace(factory, "lab", user_id=owner, document_ids=("paper",))
    await seed_objective(factory, "lab", "question")
    async with factory.begin() as db:
        obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
        obj.payload = {
            **obj.payload,
            "question": "扫描策略如何影响残余应力？",
            "variables": ["扫描策略"],
            "outcomes": ["残余应力"],
        }
        db.add(
            WorkItemORM(
                work_item_id="item",
                workspace_id="lab",
                kind="objective_research",
                title="Study",
                objective_id="question",
                current_stage="defining_scope",
                status="active",
                document_ids=["paper"],
            )
        )
    calls = []
    script = []

    async def respond(self, context, operations, *, context_state, **kwargs):
        calls.append(context.task_id)
        if len(operations) < len(script):
            turn = ModelTurn(tool_calls=(ModelToolCall(*script[len(operations)]),))
        else:
            turn = ModelTurn(content="Submitted for validation.")
        return turn, "fixture", context_state

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={SESSION_COOKIE_NAME: session["session_id"]},
    ) as client:

        async def stage(revision, *actions, item_path=ITEM):
            script[:] = actions
            response = (
                await client.post(item_path + "/tasks", json={"expected_revision": revision})
            ).json()
            assert response["code"] == 200, response
            task_id = response["data"]["task_id"]
            stream = await client.get(f"{item_path}/tasks/{task_id}/events")
            assert "event: message.completed" in stream.text, stream.text[-500:]
            async with factory() as db:
                task = await db.get(AgentTaskORM, task_id)
                assert task.status == "completed"
                return task_id, task.checkpoint["operations"]

        yield client, factory, stage, calls, owner


async def source(factory, text=TEXT, *, document_id="paper"):
    await SourceRepo.replace_document(
        "lab",
        SourceDocument(
            document_id=document_id,
            document_order=0,
            title="Reading",
            text=text,
            metadata={"source_fingerprint": sha256(text.encode()).hexdigest()},
            blocks=(SourceBlock("abstract", document_id, "paragraph", text, 0),),
        ),
    )
    async with factory.begin() as db:
        prep = await db.get(DocumentPreparationORM, document_id)
        prep.status = "ready"
        prep.preparation_fingerprint = "f" * 64


def screen(complete=False):
    return (
        "propose_paper_experiment_draft",
        dict(
            document_id="paper",
            source_labels=["S001"],
            screening_note="单道，不符合薄壁条件" if complete else "只有首页，方法、结果缺页",
            experiments=[],
            screening_complete=complete,
        ),
    )


async def test_screening(study):
    client, factory, stage, _, _ = study
    await source(factory)
    name, args = READ
    task, ops = await stage(
        0, (name, dict(args, limit=5)), screen(), (name, dict(args, offset=5)), screen()
    )
    assert ops[1]["error_code"] == "source_read_incomplete"
    assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
    detail = (await client.get(ITEM)).json()["data"]
    assert (detail["current_stage"], detail["revision"]) == ("selecting_experiments", 1), detail
    async with factory() as db:
        links = (
            await db.execute(
                select(
                    ResearchWorkItemRevisionORM.revision_kind,
                    ResearchWorkItemRevisionORM.revision_id,
                )
            )
        ).all()
        assert links == [("screening_task", task)]


def selection(complete=False):
    return (
        "propose_objective_selection",
        dict(
            coverage=[
                dict(
                    document_id="paper",
                    status="excluded" if complete else "incomplete",
                    reason="已核对单道，范围限定薄壁" if complete else "补查方法、结果和图表",
                    observations=(
                        []
                        if complete
                        else [
                            dict(
                                source_label="S001",
                                statement=s,
                                limitations=["同一模拟摘要，条件和数值待查"],
                            )
                            for s in OBS
                        ]
                    ),
                )
            ],
            selections=[],
        ),
    )


async def test_empty_selection_and_replay(study):
    from research.controllers.work_item_routes import research_execution, selection_materializer

    client, factory, stage, calls, owner = study
    await source(factory)
    await stage(0, READ, screen())
    task, ops = await stage(1, selection())
    assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
    context = await research_execution.agent_tasks.load_for_execution(
        task_id=task, user_id=owner
    )
    before = list(calls)
    assert await selection_materializer.materialize(context=context, user_id=owner) == ()
    assert calls == before
    detail = (await client.get(ITEM)).json()["data"]
    assert (detail["current_stage"], detail["revision"]) == ("synthesizing_findings", 2), detail
    async with factory() as db:
        row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        assert row.status == "running" and row.payload["selection_task_id"] == task
        assert row.payload["selection_ids"] == []
        notes = row.payload["coverage"][0]["observations"]
        assert [n["statement"] for n in notes] == OBS
        assert {n["source_refs"][0]["source_ref"] for n in notes} == {"abstract"}


@pytest.mark.parametrize("mistake", ["excluded", "wrong_label", "duplicate"])
async def test_unverified_review(study, mistake):
    client, factory, stage, _, _ = study
    await source(factory)
    await stage(0, READ, screen())
    name, proposal = selection()
    row = proposal["coverage"][0]
    if mistake == "excluded":
        row["status"] = "excluded"
    elif mistake == "duplicate":
        proposal["coverage"].append(row)
    else:
        row["observations"][1]["source_label"] = "S999"
    await stage(1, (name, proposal))
    detail = (await client.get(ITEM)).json()["data"]
    assert detail["revision"] == 1
    assert detail["blocked_reason"] == (
        "research_selection_reference_invalid"
        if mistake == "wrong_label"
        else "research_coverage_invalid"
    )
    async with factory() as db:
        row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        assert "coverage" not in row.payload and "selection_task_id" not in row.payload


@pytest.mark.parametrize("origin", ["block_id", "screening_label", "paraphrase", "measurement"])
async def test_incomplete_experiment_observation_uses_its_measurement(study, origin):
    client, factory, stage, _, _ = study
    await source(factory)
    measurement = dict(
        measurement_key="stress", outcome="残余应力", result_text=OBS[0],
        result_kind="simulated", source_labels=["S001"],
    )
    experiment = dict(
        label="模拟", scope_description="摘要", source_labels=["S001"],
        measurements=[measurement],
    )
    await stage(0, READ, ("propose_paper_experiment_draft", dict(
        document_id="paper", experiments=[experiment],
    )))
    note = dict(statement=OBS[0], limitations=["仅有摘要"])
    if origin in ("block_id", "screening_label"):
        note["source_label"] = "abstract" if origin == "block_id" else "S001"
    else:
        note.update(experiment_key="experiment-1", measurement_key="stress")
        if origin == "paraphrase":
            note["statement"] += "。"
    coverage = [dict(document_id="paper", status="incomplete", reason="缺页", observations=[note])]
    await stage(1, ("propose_objective_selection", dict(coverage=coverage, selections=[])))
    item = (await client.get(ITEM)).json()["data"]
    async with factory() as db:
        analysis = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        if origin != "measurement":
            assert item["revision"] == 1 and item["blocked_reason"] == "research_selection_reference_invalid"
            assert "coverage" not in analysis.payload
            return
        assert item["revision"] == 2 and analysis.payload["selection_ids"] == []
        saved, = analysis.payload["coverage"][0]["observations"]
        assert saved["binding_status"] == "uncertain" and saved["result_kind"] == "simulated"
        assert saved["statement"] == OBS[0] and saved["source_refs"][0]["source_ref"] == "abstract"


def abstain(complete=False):
    return (
        "propose_finding_synthesis",
        dict(
            syntheses=[],
            disposition="insufficient_evidence" if complete else "coverage_incomplete",
            reasons=["仅查到单道"] if complete else ["需补齐方法、结果和图表"],
            gaps=(
                [
                    dict(
                        document_ids=["paper"],
                        missing_evidence="同功率薄壁电流对照",
                        why_it_matters="单道无法替代多层热历史",
                        resolution_criteria="核实两组薄壁在同功率下的电流与相比例",
                    )
                ]
                if complete
                else []
            ),
        ),
    )


async def wall_question(factory):
    async with factory.begin() as db:
        obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
        obj.payload = dict(
            obj.payload,
            question="1000 W 多层薄壁中两组电流的 α 相比例差多少？",
            variables=["电流"],
            outcomes=["α 相比例"],
            constraints=["多层薄壁"],
        )


@pytest.mark.parametrize("complete,old", [(False, None), (False, 1), (True, None)])
async def test_abstain(study, complete, old):
    client, factory, stage, calls, owner = study
    if complete:
        await wall_question(factory)
    await source(factory, "F18 实验方法与图 3 确认单道沉积。" if complete else TEXT)
    if old:
        async with factory.begin() as db:
            obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
            obj.payload = dict(
                obj.payload, active_analysis_version=old, published_analysis_version=old
            )
            db.add(
                ObjectiveAnalysisORM(
                    workspace_id="lab",
                    objective_id="question",
                    analysis_version=old,
                    status="succeeded",
                    payload={"phase": "published"},
                    created_at=obj.created_at,
                    updated_at=obj.updated_at,
                )
            )
    await stage(0, READ, screen(complete))
    await stage(1, selection(complete))
    task, ops = await stage(2, abstain(complete))
    assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
    detail = (await client.get(ITEM)).json()["data"]
    assert (
        detail["status"],
        detail["current_stage"],
        detail["revision"],
        detail["blocked_reason"],
    ) == ("completed", "completed", 3, None), detail
    assert len(set(calls)) == 3
    async with factory() as db:
        version = (old or 0) + 1
        obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
        assert obj.payload.get("published_analysis_version") == old
        row = await db.get(ObjectiveAnalysisORM, ("lab", "question", version))
        assert row.status == "succeeded" and row.payload["phase"] == "abstained"
        assert row.payload["disposition"] == abstain(complete)[1]["disposition"]
        assert row.payload["finding_task_id"] == task
        assert row.payload["abstention_reason"] == row.payload["disposition"]
        gaps = row.payload["gaps"]
        assert (
            (len(gaps) == 1 and gaps[0]["gap_id"].startswith("gap_"))
            if complete
            else gaps == []
        )
        assert len(row.payload["coverage"][0]["observations"]) == (0 if complete else 3)
        links = (
            await db.execute(
                select(
                    ResearchWorkItemRevisionORM.revision_kind,
                    ResearchWorkItemRevisionORM.revision_id,
                ).where(ResearchWorkItemRevisionORM.stage == "synthesizing_findings")
            )
        ).all()
        assert links == [("objective_analysis", str(version))]
    import csv, io, json

    for path in (OBJ, OBJ.rsplit("/", 1)[0]):
        meta = (await client.get(path)).json()["meta"]["objective_work_items"]["question"]
        assert meta["analysis_version"] == version and meta["task_id"] is None
    url = OBJ + "/experiment-analysis"
    params = dict(analysis_version=version)
    snapshot = (await client.get(url, params=params)).json()["data"]
    assert snapshot["projection_version"] == "objective-evidence.v2"
    assert snapshot["findings"] == snapshot["selections"] == []
    assert snapshot["phase"] == "abstained" and snapshot["gaps"] == gaps
    await source(factory, "另一版文稿")
    assert (await client.get(url + "/export", params=params)).json()["data"] == snapshot
    file = await client.get(url + "/export", params=dict(params, format="csv"))
    records = list(csv.DictReader(io.StringIO(file.text)))
    assert [r["record_type"] for r in records] == (
        ["coverage", "gap"] if complete else ["coverage"]
    )
    assert json.loads(records[0]["record_json"]) == snapshot["coverage"][0]
    if not complete:
        assert snapshot["coverage"][0]["observations"][0]["source_refs"][0]["quote"] == TEXT
    assert "checkpoint" not in snapshot and "selection_task_id" not in snapshot


@pytest.mark.parametrize("case", ["missing", "mixed", "false_gap"])
async def test_review_accounts_for_every_in_scope_document(study, case):
    client, factory, stage, _, owner = study
    await seed_workspace(factory, "lab", user_id=owner, document_ids=("track", "outside"))
    await wall_question(factory)
    async with factory.begin() as db:
        item = await db.get(WorkItemORM, "item")
        item.document_ids = ["track", "paper", "outside"]
        objective = await db.get(ObjectiveResearchORM, ("lab", "question"))
        objective.payload = dict(objective.payload, excluded_document_ids=["outside"])
    await source(factory)
    await source(factory, "F18 实验方法与图 3 确认单道沉积。", document_id="track")
    await stage(
        0,
        READ,
        screen(),
        (READ[0], dict(READ[1], document_id="track")),
        (screen()[0], dict(screen(True)[1], document_id="track")),
    )
    name, proposal = selection(True)
    proposal["coverage"][0]["document_id"] = "track"
    if case != "missing":
        proposal["coverage"].extend(selection()[1]["coverage"])
    await stage(1, (name, proposal))
    if case == "missing":
        detail = (await client.get(ITEM)).json()["data"]
        assert (
            detail["revision"] == 1 and detail["blocked_reason"] == "research_coverage_invalid"
        )
        return
    name, proposal = abstain(case == "false_gap")
    if proposal["gaps"]:
        proposal["gaps"][0]["document_ids"] = ["track"]
    await stage(2, (name, proposal))
    detail = (await client.get(ITEM)).json()["data"]
    if case == "false_gap":
        assert (
            detail["revision"] == 2
            and detail["blocked_reason"] == "research_finding_proposal_invalid"
        )
        return
    assert detail["status"] == "completed"
    review = (await client.get(OBJ + "/experiment-analysis?analysis_version=1")).json()["data"]
    assert {row["document_id"]: row["status"] for row in review["coverage"]} == {
        "track": "excluded",
        "paper": "incomplete",
    }
    assert review["disposition"] == "coverage_incomplete" and not review["gaps"]


async def test_cannot_turn_missing_pages_into_a_gap(study):
    client, factory, stage, _, _ = study
    await source(factory)
    await stage(0, READ, screen())
    await stage(1, selection())
    await stage(2, abstain(True))
    detail = (await client.get(ITEM)).json()["data"]
    assert (
        detail["revision"] == 2
        and detail["blocked_reason"] == "research_finding_proposal_invalid"
    )
    async with factory() as db:
        row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        assert row.status == "running" and row.payload["coverage"] and "gaps" not in row.payload


LIMIT = "五张 SEM 图像，独立制造次数未知"
WALL = (
    "F21 §3 表 2 §4.1 图 5(a)。多层薄壁。1000 W，0 A 组 85.9%，200 A 组 88.5%，SEM 图像定量 α 相比例。"
    + LIMIT
)


def wall_draft():
    labels = ["S001"]
    cites = dict(source_labels=labels, binding_source_labels=labels)
    series = dict(
        label="F21",
        scope_description="同功率薄壁组",
        design_type="parallel",
        source_labels=labels,
        variants=[
            dict(variant_key=k, variant_label=k + " A", identity_specificity="exact", **cites)
            for k in ("0", "200")
        ],
        test_conditions=[
            dict(
                test_key="sem",
                test_type="microscopy",
                method="SEM 图像定量",
                protocol_specificity="exact",
                protocol_completeness="partial",
                **cites,
            )
        ],
        measurements=[
            dict(
                measurement_key="m" + k,
                variant_key=k,
                test_key="sem",
                outcome="α 相比例",
                value=v,
                unit="%",
                source_labels=labels,
                variant_binding_source_labels=labels,
                test_binding_source_labels=labels,
            )
            for k, v in [("0", 85.9), ("200", 88.5)]
        ],
        comparisons=[
            dict(
                comparison_key="current",
                baseline_variant_key="0",
                target_variant_key="200",
                outcome="α 相比例",
                baseline_measurement_keys=["m0"],
                target_measurement_keys=["m200"],
                changed_variables=[
                    dict(name="电流", baseline_value=0, target_value=200, unit="A")
                ],
                matched_conditions=[dict(name="功率", value=1000, unit="W")],
                **cites,
            )
        ],
    )
    return ("propose_paper_experiment_draft", dict(document_id="paper", experiments=[series]))


def wall_selection():
    return (
        "propose_objective_selection",
        dict(
            coverage=[dict(document_id="paper", status="selected", reason="同功率")],
            selections=[
                dict(
                    experiment_key="experiment-1",
                    outcome="α 相比例",
                    measurement_keys=["m0", "m200"],
                    comparison_keys=["current"],
                    reason="同功率薄壁",
                    limitations=[LIMIT],
                )
            ],
        ),
    )


def wall_synthesis():
    return (
        "propose_finding_synthesis",
        dict(
            syntheses=[
                dict(
                    selection_keys=["selection-1"],
                    statement="1000 W 下 200 A 相对 0 A 的报告中心值高 2.6 个百分点",
                    synthesis_status="single_study",
                    attribution_scope="descriptive_only",
                    certainty=0.8,
                    limitations=[LIMIT],
                )
            ]
        ),
    )


@pytest.mark.parametrize("case", ["accepted", "stale_before", "stale_during", "no_selection"])
async def test_resume_v1_after_selection(study, case, monkeypatch):
    from copy import deepcopy
    from research.controllers.work_item_routes import finding_materializer

    client, factory, stage, calls, _ = study
    await wall_question(factory)
    await source(factory, WALL)
    first, _ = await stage(0, READ, wall_draft())
    await stage(1, wall_selection())
    async with factory.begin() as db:
        # An upgrade between stages leaves the immutable selections and v1 input snapshot.
        analysis = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        data = dict(analysis.payload, analysis_contract_version="research-work-item.v1")
        for field in (
            "objective_snapshot",
            "coverage",
            "selection_task_id",
            "selection_revision",
            "selection_ids",
            "revision_ids",
            "source_versions",
        ):
            del data[field]
        analysis.payload = data
        reconstruction = await db.get(AgentTaskORM, first)
        checkpoint = deepcopy(reconstruction.checkpoint)
        del checkpoint["research_state"]["proposal_version"]
        read = checkpoint["operations"][0]["result"]["data"]
        del read["canonical_length"], read["content_offset"]
        draft = checkpoint["operations"][-1]["result"]["data"]
        del draft["source_version"], draft["read_digests"]
        reconstruction.checkpoint = checkpoint
        if case == "no_selection":
            link = await db.scalar(
                select(ResearchWorkItemRevisionORM).where(
                    ResearchWorkItemRevisionORM.revision_kind
                    == "objective_experiment_selection"
                )
            )
            await db.delete(link)
    if case in {"stale_before", "no_selection"}:
        if case == "stale_before":
            await source(factory, WALL + "修订")
        before = await counts(factory), list(calls)
        error = (await client.post(ITEM + "/tasks", json={"expected_revision": 2})).json()
        assert error["data"]["code"] == (
            "prepared_document_input_stale"
            if case == "stale_before"
            else "research_finding_selection_unknown"
        )
        assert (await counts(factory), calls) == before
        return
    if case == "stale_during":
        commit = finding_materializer.materialize

        async def change(**kwargs):
            await source(factory, WALL + "修订")
            return await commit(**kwargs)

        monkeypatch.setattr(finding_materializer, "materialize", change)
    await stage(2, wall_synthesis())
    detail = (await client.get(ITEM)).json()["data"]
    objective = (await client.get(OBJ)).json()["data"]
    if case == "stale_during":
        assert (
            detail["revision"] == 2
            and detail["blocked_reason"] == "prepared_document_input_stale"
        )
        assert objective["published_analysis_version"] is None
    else:
        assert detail["revision"] == 3 and objective["published_analysis_version"] == 1
        result = (await client.get(OBJ + "/experiment-analysis?analysis_version=1")).json()[
            "data"
        ]
        assert result["projection_version"] == "paper-experiment-analysis.v1"
        assert "coverage" not in result and len(result["findings"]) == 1


async def test_wall_comparison(study):
    from decimal import Decimal
    from research.application.results.experiment_query_service import read_analysis_bundle

    client, factory, stage, _, _ = study
    await wall_question(factory)
    await source(factory, WALL)
    for i, actions in enumerate(
        [(READ, wall_draft()), (wall_selection(),), (wall_synthesis(),)]
    ):
        _, ops = await stage(i, *actions)
        detail = (await client.get(ITEM)).json()["data"]
        assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
        assert detail["revision"] == i + 1, detail
    result = await read_analysis_bundle("lab", "question", 1)
    values = {
        m.measurement_key: Decimal(str(m.value))
        for m in result.revisions[0].revision.measurements
    }
    assert values["m200"] - values["m0"] == Decimal("2.6")
    assert len(result.findings) == 1 and LIMIT in result.findings[0].limitations
    async with factory() as db:
        obj = await db.get(ObjectiveResearchORM, ("lab", "question"))
        assert obj.payload["published_analysis_version"] == 1


async def counts(factory):
    from sqlalchemy import func
    from infra.persistence.postgres.models.chat import AgentOperationORM, ChatModelCallORM

    async with factory() as db:
        return [
            await db.scalar(select(func.count()).select_from(model))
            for model in (AgentTaskORM, AgentOperationORM, ChatModelCallORM)
        ]


KEYS = ["m_strategy_stress_difference", "m_parallel_scan_stress", "m_thermal_history_relation"]


@pytest.mark.parametrize(
    "case",
    [
        "complete_receipt",
        "missing_scope",
        "missing_read",
        "wrong_key",
        "wrong_metric",
        "unbound_numeric",
        "new",
    ],
)
async def test_revalidate(study, case):
    from copy import deepcopy
    import json

    client, factory, stage, calls, _ = study
    await source(factory)
    issues = (
        []
        if case == "missing_scope"
        else [dict(kind="coverage_incomplete", detail="方法和结果缺页")]
    )
    series = dict(
        label="模拟",
        scope_description="摘要",
        source_labels=["S001"],
        unresolved_issues=issues,
        measurements=[
            dict(
                measurement_key=k,
                outcome="残余应力",
                result_kind="simulated",
                result_text=s,
                source_labels=["S001"],
            )
            for k, s in zip(KEYS, OBS, strict=True)
        ],
    )
    if case == "unbound_numeric":
        # A measurement can have a number and a narrative at the same time.
        series["measurements"][0].update(value=0, unit="MPa")
    first, ops = await stage(
        0,
        READ,
        ("propose_paper_experiment_draft", dict(document_id="paper", experiments=[series])),
    )
    assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
    entries = [
        dict(
            experiment_key="experiment-1",
            outcome="残余应力",
            measurement_keys=[key],
            reason="摘要所述",
            missing_context=["缺少试验条件"],
        )
        for key in KEYS
    ]
    if case == "wrong_key":
        entries[-1]["measurement_keys"] = ["missing"]
    if case == "wrong_metric":
        entries[-1]["outcome"] = "温度"
    task, ops = await stage(
        1,
        (
            "propose_objective_selection",
            dict(
                selections=entries,
                coverage=[dict(document_id="paper", status="selected", reason="摘要")],
            ),
        ),
    )
    assert ops[-1]["status"] == "succeeded", ops[-1]["result"]
    async with factory.begin() as db:
        item = await db.get(WorkItemORM, "item")
        assert item.revision == 1 and item.blocked_reason
        # Simulate the stored shape of a v1 rejection in the private schema only.
        item.blocked_reason = "research_selection_reference_invalid"
        if case != "new":
            row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
            data = dict(row.payload, analysis_contract_version="research-work-item.v1")
            data.pop("objective_snapshot")
            row.payload = data
            t = await db.get(AgentTaskORM, first)
            old = deepcopy(t.checkpoint)
            old["research_state"].pop("proposal_version")
            draft = old["operations"][-1]["result"]["data"]
            draft.pop("read_digests")
            draft.pop("source_version")
            if case == "missing_read":
                old["operations"] = old["operations"][1:]
            t.checkpoint = old
            t = await db.get(AgentTaskORM, task)
            old = deepcopy(t.checkpoint)
            state = old["research_state"]
            state.pop("proposal_version")
            state.pop("document_inputs")
            for field in ["material_scope", "requested_comparator"]:
                state["objective_snapshot"].pop(field)
            proposal = old["operations"][-1]["result"]["data"]
            proposal.pop("coverage")
            encoded = json.dumps(
                {"selections": proposal["selections"]},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            proposal["proposal_digest"] = sha256(encoded.encode()).hexdigest()
            t.checkpoint = old
    before = await counts(factory), list(calls)
    request = dict(expected_revision=1, revalidate_task_id=task)
    assert (await client.post(ITEM + "/tasks", json=dict(request, retry_task_id=task))).json()[
        "code"
    ] != 200
    assert (
        await client.post(ITEM + "/tasks", json=dict(request, revalidate_task_id=first))
    ).json()["code"] == 200204
    result = (await client.post(ITEM + "/tasks", json=request)).json()
    assert (await counts(factory), calls) == before
    detail = (await client.get(ITEM)).json()["data"]
    if case == "complete_receipt":
        assert result["data"] == dict(task_id=task, status="completed"), result
        assert detail["revision"] == 2 and detail["blocked_reason"] is None
        async with factory() as db:
            row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
            notes = row.payload["coverage"][0]["observations"]
            assert len(notes) == 3 and all(n["result_kind"] == "simulated" for n in notes)
            assert all(n["binding_status"] == "uncertain" for n in notes)
            assert all(
                n["source_refs"][0]["source_digest"] == sha256(TEXT.encode()).hexdigest()
                for n in notes
            )
            assert row.payload["selection_ids"] == []
            assert (await db.get(AgentTaskORM, task)).checkpoint == old
        await stage(2, abstain())
        assert (await client.get(ITEM)).json()["data"]["revision"] == 3
    else:
        assert (
            detail["revision"] == 1
            and detail["blocked_reason"]
            == {
                "missing_scope": "research_coverage_invalid",
                "missing_read": "research_selection_reference_invalid",
                "wrong_key": "research_selection_reference_invalid",
                "wrong_metric": "research_selection_outcome_mismatch",
                "unbound_numeric": "research_selection_binding_incomplete",
                "new": "research_selection_binding_incomplete",
            }[case]
        ), result


async def test_explicit_screening_retry_retires_only_a_committed_replacement(study, monkeypatch):
    from research.controllers.work_item_routes import research_execution

    client, factory, stage, calls, owner = study
    await source(factory)
    await stage(0, READ, screen())
    name, proposal = selection()
    proposal["coverage"][0]["status"] = "excluded"
    rejected, _ = await stage(1, (name, proposal))
    async with factory.begin() as db:
        previous = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        frozen = dict(previous.payload, analysis_contract_version="research-work-item.v1")
        previous.payload = frozen
    before = await counts(factory), list(calls)
    request = dict(work_item_id="item", user_id=owner, expected_revision=1, retry_task_id=rejected)

    async def fail_admission(db, **kwargs):
        await db.flush()
        raise RuntimeError("admission failed")

    with monkeypatch.context() as patch:
        patch.setattr(research_execution.agent_tasks, "insert_research_task", fail_admission)
        with pytest.raises(RuntimeError, match="admission failed"):
            await research_execution.create_task(**request)
    assert (await counts(factory), calls) == before
    async with factory() as db:
        assert (await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))).payload == frozen
        assert await db.get(ObjectiveAnalysisORM, ("lab", "question", 2)) is None
        assert (await db.get(ObjectiveResearchORM, ("lab", "question"))).payload["active_analysis_version"] == 1
    replacement, status = await research_execution.create_task(**request)
    assert replacement != rejected and status == "accepted" and calls == before[1]
    async with factory() as db:
        previous = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        assert previous.status == previous.payload["status"] == previous.payload["phase"] == "failed"
        assert previous.payload["error_code"] == "research_analysis_superseded"
        assert previous.payload["superseded_task_id"] == rejected
        assert previous.payload["superseded_by_analysis_version"] == 2
        assert previous.payload["document_inputs"] == frozen["document_inputs"]
        assert (await db.get(ObjectiveAnalysisORM, ("lab", "question", 2))).status == "running"
        objective = await db.get(ObjectiveResearchORM, ("lab", "question"))
        assert objective.payload["active_analysis_version"] == 2
        assert not objective.payload.get("published_analysis_version")


async def test_published_comparison_survives_incomplete_followup(study):
    import csv
    import io
    from workspace.application.graph.projection import node_id

    client, factory, stage, calls, owner = study
    await wall_question(factory)
    await source(factory, WALL)
    await stage(0, READ, wall_draft())
    await stage(1, wall_selection())
    await stage(2, wall_synthesis())
    url = OBJ + "/experiment-analysis"
    published = (await client.get(url, params={"analysis_version": 1})).json()["data"]
    assert published["phase"] == "published"
    (finding,) = published["findings"]
    assert LIMIT in finding["limitations"]

    # A later Work Item reviews a newly supplied abstract for the same question.
    await seed_workspace(factory, "lab", user_id=owner, document_ids=("follow-up",))
    quote = "摘要提及薄壁电流试验，未给出相比例。"
    await source(factory, quote, document_id="follow-up")
    async with factory.begin() as db:
        db.add(
            WorkItemORM(
                work_item_id="follow-up",
                workspace_id="lab",
                kind="objective_research",
                title="Review the new abstract",
                objective_id="question",
                current_stage="defining_scope",
                status="active",
                document_ids=["follow-up"],
            )
        )
    path = "/api/v1/research-work-items/follow-up"
    await stage(
        0,
        (READ[0], dict(READ[1], document_id="follow-up")),
        (screen()[0], dict(screen()[1], document_id="follow-up")),
        item_path=path,
    )
    name, proposal = selection()
    proposal["coverage"][0].update(
        document_id="follow-up",
        observations=[
            dict(source_label="S001", statement=quote, limitations=["未核对试样条件"])
        ],
    )
    await stage(1, (name, proposal), item_path=path)
    await stage(2, abstain(), item_path=path)
    assert len(set(calls)) == 6
    detail = (await client.get(OBJ)).json()
    current = detail["meta"]["objective_work_items"]["question"]
    assert (current["work_item_id"], current["analysis_version"]) == ("follow-up", 2)
    assert detail["data"]["published_analysis_version"] == 1
    review = (await client.get(url, params={"analysis_version": 2})).json()["data"]
    assert review["disposition"] == "coverage_incomplete"
    assert review["coverage"][0]["observations"][0]["statement"] == quote
    assert review["findings"] == review["gaps"] == review["selections"] == []
    assert (await client.get(url, params={"analysis_version": 1})).json()["data"] == published
    for version, expected in [
        (1, ["measurement", "measurement", "coverage"]),
        (2, ["coverage"]),
    ]:
        file = await client.get(
            url + "/export", params=dict(analysis_version=version, format="csv")
        )
        records = list(csv.DictReader(io.StringIO(file.text)))
        assert {r["analysis_version"] for r in records} == {str(version)}
        assert [r["record_type"] for r in records] == expected
    graph = f"/api/v1/workspaces/lab/graph/nodes/{node_id('objective', 'question')}/neighbors"
    page = (await client.get(graph, params={"direction": "out"})).json()["data"]
    assert [n["id"] for n in page["nodes"] if n["kind"] == "finding"] == [
        node_id("finding", finding["finding_id"])
    ]


async def test_single_measurement_can_abstain_without_fabricating_a_comparison(study):
    client, factory, stage, _, _ = study
    await wall_question(factory)
    await source(factory, WALL)
    await stage(0, READ, wall_draft())
    name, proposal = wall_selection()
    proposal["selections"][0].update(measurement_keys=["m0"], comparison_keys=[])
    await stage(1, (name, proposal))
    await stage(
        2,
        (
            "propose_finding_synthesis",
            dict(
                syntheses=[
                    dict(
                        selection_keys=["selection-1"],
                        statement="确认了一组读数，仍需对照。",
                        synthesis_status="insufficient_confirmation",
                        attribution_scope="descriptive_only",
                        certainty=0.6,
                        limitations=[LIMIT],
                    )
                ]
            ),
        ),
    )
    review = (await client.get(OBJ + "/experiment-analysis?analysis_version=1")).json()["data"]
    assert review["disposition"] == "insufficient_confirmation"
    assert len(review["selections"]) == 1
    assert review["phase"] == "abstained" and review["findings"] == review["gaps"] == []


async def test_stale_during_stream(study, monkeypatch):
    from research.controllers.work_item_routes import selection_materializer

    client, factory, stage, _, _ = study
    await source(factory)
    await stage(0, READ, screen())
    original = selection_materializer.materialize

    async def change(**kwargs):
        await source(factory, TEXT + "修订")
        return await original(**kwargs)

    monkeypatch.setattr(selection_materializer, "materialize", change)
    await stage(1, selection())
    detail = (await client.get(ITEM)).json()["data"]
    assert (
        detail["revision"] == 1 and detail["blocked_reason"] == "prepared_document_input_stale"
    )


async def test_rollback_after_stage_flush(study, monkeypatch):
    from research.controllers.work_item_routes import work_items
    from exceptions import RequestInvalidException

    client, factory, stage, _, _ = study
    await source(factory)
    await stage(0, READ, screen())
    await stage(1, selection())
    commit = work_items.commit_task_revisions

    async def fail_after_flush(*args, **kwargs):
        result = await commit(*args, **kwargs)
        assert result.revision == 3
        raise RequestInvalidException(data={"code": "research_stage_result_invalid"})

    monkeypatch.setattr(work_items, "commit_task_revisions", fail_after_flush)
    await stage(2, abstain())
    detail = (await client.get(ITEM)).json()["data"]
    assert (
        detail["revision"] == 2 and detail["blocked_reason"] == "research_stage_result_invalid"
    )
    async with factory() as db:
        row = await db.get(ObjectiveAnalysisORM, ("lab", "question", 1))
        assert (
            row.status == "running"
            and row.payload["coverage"]
            and "finding_task_id" not in row.payload
        )
        assert (await db.get(ObjectiveResearchORM, ("lab", "question"))).payload.get(
            "published_analysis_version"
        ) is None
        assert not await db.scalar(
            select(ResearchWorkItemRevisionORM).where(
                ResearchWorkItemRevisionORM.revision_kind == "objective_analysis"
            )
        )
