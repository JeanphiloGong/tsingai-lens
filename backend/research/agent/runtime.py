"""Research Agent composition root."""

from agent_core.application.agent_task_execution import AgentTaskExecution
from agent_core.repositories.agent_task_repository import AgentTaskRepository

from research.agent.profile import RESEARCH_AGENT_PROFILE
from research.agent.registry import research_registry


research_task_repository = AgentTaskRepository()
research_task_execution = AgentTaskExecution(
    research_task_repository,
    research_registry,
    profile=RESEARCH_AGENT_PROFILE,
)


__all__ = ["research_task_execution", "research_task_repository"]
