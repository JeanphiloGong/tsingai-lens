"""Conversation Agent composition root."""

from agent_core.application.agent_task_execution import AgentTaskExecution
from agent_core.repositories.agent_task_repository import AgentTaskRepository

from conversation.agent.profile import CONVERSATION_AGENT_PROFILE
from conversation.agent.registry import conversation_registry
from conversation.agent.task_service import TaskService


conversation_task_repository = AgentTaskRepository()
conversation_task_execution = AgentTaskExecution(
    conversation_task_repository,
    conversation_registry,
    profile=CONVERSATION_AGENT_PROFILE,
)
conversation_task_service = TaskService(
    conversation_task_repository,
    conversation_task_execution,
)


__all__ = [
    "conversation_task_execution",
    "conversation_task_repository",
    "conversation_task_service",
]
