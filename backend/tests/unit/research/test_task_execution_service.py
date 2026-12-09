from dataclasses import dataclass

import pytest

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

    async def load_for_execution(self, *, task_id: str, user_id: str) -> object:
        self.loaded = True
        return self.context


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
