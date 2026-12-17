from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from exceptions import ResourceNotFoundException
from research.application import task_execution_service
from research.application.task_execution_service import ResearchTaskExecution


@pytest.fixture
def anyio_backend():
    return "asyncio"


@dataclass
class FakeAgentExecution:
    status: str

    async def run_task(self, *, task_id: str, user_id: str) -> str:
        return self.status


@dataclass
class FakeAgentTasks:
    context: object
    loaded: bool = False
    inserted: list[dict] = field(default_factory=list)

    async def insert_research_task(self, db, **kwargs):
        self.inserted.append(kwargs)

    async def load_for_execution(self, *, task_id: str, user_id: str) -> object:
        self.loaded = True
        return self.context


class FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakeSession:
    def __init__(self, item, objective):
        self.item = item
        self.objective = objective

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def begin(self):
        return FakeTransaction()

    async def scalar(self, statement):
        return self.item

    async def execute(self, statement):
        return SimpleNamespace(one_or_none=lambda: None)

    async def get(self, model, identity, **kwargs):
        return self.objective


@pytest.mark.anyio
async def test_completed_agent_task_is_handed_to_research():
    tasks = FakeAgentTasks(context=object())
    accepted: list[tuple[object, str]] = []

    async def accept(context, user_id):
        accepted.append((context, user_id))

    service = ResearchTaskExecution(
        agent_execution=FakeAgentExecution("completed"),
        agent_tasks=tasks,
        accept_task_output=accept,
    )

    assert await service.execute(task_id="task-1", user_id="user-1") == "completed"
    assert tasks.loaded is True
    assert accepted == [(tasks.context, "user-1")]


@pytest.mark.anyio
async def test_non_completed_agent_task_is_not_handed_to_research():
    tasks = FakeAgentTasks(context=object())
    accepted: list[tuple[object, str]] = []

    async def accept(context, user_id):
        accepted.append((context, user_id))

    service = ResearchTaskExecution(
        agent_execution=FakeAgentExecution("interrupted"),
        agent_tasks=tasks,
        accept_task_output=accept,
    )

    assert await service.execute(task_id="task-1", user_id="user-1") == "interrupted"
    assert tasks.loaded is False
    assert accepted == []


@pytest.mark.anyio
async def test_experiment_task_receives_objective_and_discovery_context(monkeypatch):
    item = SimpleNamespace(
        work_item_id="work-item-1",
        workspace_id="workspace-1",
        objective_id="objective-1",
        title="Research objective",
        status="active",
        kind="objective_research",
        blocked_reason=None,
        requires_user_confirmation=False,
        current_stage="defining_scope",
        document_ids=["paper-a", "paper-b", "paper-excluded"],
        revision=0,
    )
    objective = SimpleNamespace(
        payload={
            "question": "How does laser power affect porosity?",
            "material_scope": ["Ti-6Al-4V"],
            "variables": ["laser power"],
            "outcomes": ["porosity"],
            "constraints": ["same scan speed"],
            "requested_comparator": "baseline",
            "seed_document_ids": ["paper-a", "paper-excluded"],
            "excluded_document_ids": ["paper-excluded"],
            "reading_sources": [
                {
                    "document_id": "paper-a",
                    "source_refs": ["methods-3", "results-4"],
                    "role": "inspect",
                },
                {
                    "document_id": "paper-excluded",
                    "source_refs": ["abstract"],
                    "role": "background",
                },
                {
                    "document_id": "other-paper",
                    "source_refs": ["methods-1"],
                    "role": "inspect",
                },
            ],
        }
    )
    session = FakeSession(item, objective)
    monkeypatch.setattr(
        task_execution_service.database,
        "AsyncSessionLocal",
        lambda: session,
    )
    tasks = FakeAgentTasks(context=object())
    service = ResearchTaskExecution(
        agent_execution=FakeAgentExecution("completed"),
        agent_tasks=tasks,
        accept_task_output=lambda context, user_id: _noop(),
    )

    await service.create_task(
        work_item_id="work-item-1",
        user_id="owner-1",
        expected_revision=0,
    )

    request = tasks.inserted[0]
    state = request["initial_checkpoint"]["research_state"]
    assert state["objective_snapshot"] == {
        "objective_id": "objective-1",
        "question": "How does laser power affect porosity?",
        "material_scope": ["Ti-6Al-4V"],
        "variables": ["laser power"],
        "outcomes": ["porosity"],
        "constraints": ["same scan speed"],
        "requested_comparator": "baseline",
    }
    assert state["document_ids"] == ["paper-a", "paper-b"]
    assert state["seed_document_ids"] == ["paper-a"]
    assert state["reading_sources"] == [objective.payload["reading_sources"][0]]
    assert "paper_experiment_drafts" not in state
    assert (
        "How does laser power affect porosity?" in request["initial_message"]["content"]
    )
    assert "paper-a" in request["initial_message"]["content"]
    assert "paper-excluded" not in request["initial_message"]["content"]
    assert "other-paper" not in request["initial_message"]["content"]
    prompt = request["initial_message"]["content"]
    assert "propose_paper_experiment_draft" in prompt
    assert "variant_binding_source_labels" in prompt
    assert "test_binding_source_labels" in prompt
    assert "protocol_specificity" in prompt and "protocol_completeness" in prompt


@pytest.mark.anyio
async def test_experiment_task_requires_an_objective(monkeypatch):
    item = SimpleNamespace(
        work_item_id="work-item-1",
        workspace_id="workspace-1",
        objective_id=None,
        title="Research objective",
        status="active",
        kind="objective_research",
        blocked_reason=None,
        requires_user_confirmation=False,
        current_stage="defining_scope",
        document_ids=["paper-a"],
        revision=0,
    )
    session = FakeSession(item, None)
    monkeypatch.setattr(
        task_execution_service.database,
        "AsyncSessionLocal",
        lambda: session,
    )
    tasks = FakeAgentTasks(context=object())
    service = ResearchTaskExecution(
        agent_execution=FakeAgentExecution("completed"),
        agent_tasks=tasks,
        accept_task_output=lambda context, user_id: _noop(),
    )

    with pytest.raises(ResourceNotFoundException) as error:
        await service.create_task(
            work_item_id="work-item-1",
            user_id="owner-1",
            expected_revision=0,
        )

    assert error.value.data["code"] == "objective_not_found"
    assert tasks.inserted == []


async def _noop():
    return None
