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
