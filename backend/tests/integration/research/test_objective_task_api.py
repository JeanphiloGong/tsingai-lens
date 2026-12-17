import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from agent_core.runtime.model import ModelTurn
from agent_core.runtime.task_execution import AgentTaskExecution
from infra.identity.client import SESSION_COOKIE_NAME
from infra.persistence.postgres.models.chat import AgentTaskORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from main import app
from tests.support.postgres import seed_objective, seed_workspace

pytestmark = pytest.mark.anyio
OBJECTIVES = "/api/v1/workspaces/lab/objectives"
TASKS = "/api/v1/research-work-items/porosity-study/tasks"


@pytest.fixture
async def client(postgres_session_factory, identity_subjects):
    session = await identity_subjects.issue_session(email="owner@example.test")
    await seed_workspace(
        postgres_session_factory,
        "lab",
        user_id=session["user"]["user_id"],
        document_ids=("paper-a", "paper-b"),
    )
    await seed_objective(postgres_session_factory, "lab", "power")
    await seed_objective(postgres_session_factory, "lab", "unlinked")
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkItemORM(
                workspace_id="lab",
                objective_id="power",
                work_item_id="porosity-study",
                kind="objective_research",
                status="active",
                current_stage="defining_scope",
                title="Laser power and porosity",
                document_ids=["paper-a", "paper-b"],
            )
        )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={SESSION_COOKIE_NAME: session["session_id"]},
    ) as browser:
        yield browser


async def progress(client):
    response = (await client.get(f"{OBJECTIVES}/power")).json()
    assert response["code"] == 200, response
    return response["meta"]["objective_work_items"]["power"]


async def test_stage_identity_is_owned_and_parallel_clicks_claim_one_task(
    client, postgres_session_factory
):
    item = await progress(client)
    assert item["work_item_id"] == "porosity-study"
    assert item["current_stage"] == "defining_scope" and item["revision"] == 0
    assert item["task_id"] is None and item["document_count"] == 2
    page = (await client.get(OBJECTIVES)).json()
    assert page["meta"]["objective_work_items"] == {"power": item}
    assert (await client.get(OBJECTIVES, params={"limit": 1, "offset": 1})).json()[
        "meta"
    ] is None
    responses = await asyncio.gather(
        *[client.post(TASKS, json={"expected_revision": 0}) for _ in range(2)]
    )
    assert all(r.json()["code"] == 200 for r in responses)
    task_id = responses[0].json()["data"]["task_id"]
    assert responses[1].json()["data"]["task_id"] == task_id
    item = await progress(client)
    assert item["task_id"] == task_id and item["task_status"] == "accepted"
    assert "checkpoint" not in item and "operations" not in item
    async with postgres_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(AgentTaskORM)) == 1
    stale = await client.post(TASKS, json={"expected_revision": 1})
    assert stale.json()["data"]["code"] == "research_revision_conflict"
    client.cookies.set(SESSION_COOKIE_NAME, "fixture:other@example.test")
    assert (await client.get(OBJECTIVES)).json()["data"][
        "code"
    ] == "workspace_not_found"
    assert (await client.post(TASKS, json={"expected_revision": 0})).json()[
        "code"
    ] == 200201
    assert (await client.get(f"{TASKS}/{task_id}/events")).json()["code"] == 200201


async def test_finished_message_is_not_a_stage_commit_and_retry_is_explicit(
    client, monkeypatch
):
    calls = 0

    async def respond(self, context, operations, *, context_state=None, **kwargs):
        nonlocal calls
        calls += 1
        return (
            ModelTurn(content="Insufficient detail to reconstruct a series."),
            "fixture",
            context_state,
        )

    monkeypatch.setattr(AgentTaskExecution, "respond", respond)
    task_id = (await client.post(TASKS, json={"expected_revision": 0})).json()["data"][
        "task_id"
    ]
    stream = await client.get(f"{TASKS}/{task_id}/events?after_revision=0")
    assert "event: message.completed" in stream.text
    item = await progress(client)
    assert item["task_status"] == "completed" and item["revision"] == 0
    assert item["blocked_reason"] == "research_stage_result_invalid"
    assert calls == 1
    stale = await client.post(TASKS, json={"expected_revision": 0})
    assert stale.json()["data"]["code"] == "research_revision_conflict"
    assert await progress(client) == item
    retry_body = {"expected_revision": 0, "retry_task_id": task_id}
    retry = (await client.post(TASKS, json=retry_body)).json()["data"]["task_id"]
    assert retry != task_id and calls == 1
    assert (await client.post(TASKS, json=retry_body)).json()["code"] == 200204
    assert (await progress(client))["blocked_reason"] is None
    await client.get(f"{TASKS}/{task_id}/events")
    assert (await progress(client))["task_id"] == retry and calls == 1


@pytest.mark.parametrize("status", ["failed", "cancelled"])
async def test_only_the_current_unsuccessful_task_can_be_retried(client, status):
    first = (await client.post(TASKS, json={"expected_revision": 0})).json()["data"][
        "task_id"
    ]
    await AgentTaskRepository().save_checkpoint(
        task_id=first,
        expected_revision=0,
        status=status,
        checkpoint={"error_code": "provider_timeout"},
    )
    item = await progress(client)
    assert item["task_status"] == status and item["error_code"] == "provider_timeout"
    for body in (
        {"expected_revision": 0},
        {"expected_revision": 0, "retry_task_id": "other"},
    ):
        assert (await client.post(TASKS, json=body)).json()["code"] == 200204
    body = {"expected_revision": 0, "retry_task_id": first}
    results = await asyncio.gather(*(client.post(TASKS, json=body) for _ in range(2)))
    assert sorted(result.json()["code"] for result in results) == [200, 200204]
    assert (await progress(client))["task_id"] != first


async def test_saved_draft_is_checked_without_starting_or_replaying_the_model(client):
    task_id = (await client.post(TASKS, json={"expected_revision": 0})).json()["data"][
        "task_id"
    ]
    await AgentTaskRepository().save_checkpoint(
        task_id=task_id, expected_revision=0, status="completed", checkpoint={}
    )
    assert (await progress(client))["blocked_reason"] is None
    premature = await client.post(
        TASKS, json={"expected_revision": 0, "retry_task_id": task_id}
    )
    assert premature.json()["code"] == 200204
    results = await asyncio.gather(
        *(client.post(TASKS, json={"expected_revision": 0}) for _ in range(2))
    )
    assert {r.json()["data"]["code"] for r in results} <= {
        "research_stage_result_invalid",
        "research_revision_conflict",
    }
    item = await progress(client)
    assert item["task_id"] == task_id and item["revision"] == 0
    assert item["blocked_reason"] == "research_stage_result_invalid"


async def test_interrupted_external_operation_cannot_be_restarted(client):
    task_id = (await client.post(TASKS, json={"expected_revision": 0})).json()["data"][
        "task_id"
    ]
    await AgentTaskRepository().save_checkpoint(
        task_id=task_id,
        expected_revision=0,
        status="interrupted",
        checkpoint={"operations": [{"status": "needs_reconciliation"}]},
    )
    assert (await progress(client))["task_status"] == "interrupted"
    assert (await client.post(TASKS, json={"expected_revision": 0})).json()[
        "code"
    ] == 200204
    assert (await progress(client))["task_id"] == task_id
