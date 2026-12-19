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

        async def stage(revision, *actions):
            script[:] = actions
            response = (
                await client.post(ITEM + "/tasks", json={"expected_revision": revision})
            ).json()
            assert response["code"] == 200, response
            task_id = response["data"]["task_id"]
            stream = await client.get(f"{ITEM}/tasks/{task_id}/events")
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
