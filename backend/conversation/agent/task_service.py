from __future__ import annotations

from collections.abc import AsyncIterator
import logging

from agent_core.application.agent_task_execution import AgentTaskExecution
from agent_core.repositories.agent_task_repository import AgentTaskRepository


logger = logging.getLogger(__name__)


class TaskService:
    def __init__(self, repository: AgentTaskRepository, execution: AgentTaskExecution) -> None:
        self.repository = repository
        self.execution = execution

    async def read_task(
        self, *, conversation_id: str, task_id: str, user_id: str,
        include_operations: bool = False,
    ) -> dict[str, object]:
        return await self.repository.read_task(
            conversation_id=conversation_id,
            task_id=task_id,
            user_id=user_id,
            include_operations=include_operations,
        )

    async def list_tasks(
        self,
        *,
        conversation_id: str,
        user_id: str,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[dict[str, object], ...]:
        return await self.repository.list_tasks(
            conversation_id=conversation_id,
            user_id=user_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def list_task_messages(
        self,
        *,
        conversation_id: str,
        task_id: str,
        user_id: str,
        after_revision: int,
    ) -> tuple[dict[str, object], ...]:
        return await self.repository.list_task_messages(
            conversation_id=conversation_id,
            task_id=task_id,
            user_id=user_id,
            after_revision=after_revision,
        )

    async def stream_task(
        self,
        *,
        conversation_id: str,
        task_id: str,
        user_id: str,
        after_revision: int,
    ) -> AsyncIterator[dict[str, object]]:
        async for event in self.execution.stream_task(
            conversation_id=conversation_id,
            task_id=task_id,
            user_id=user_id,
            after_revision=after_revision,
        ):
            yield event

    async def stop(
        self, *, conversation_id: str, task_id: str, user_id: str, request_id: str
    ) -> None:
        logger.info(
            "task stop requested",
            extra={"request_id": request_id, "task_id": task_id},
        )
        await self.repository.stop_task(
            conversation_id=conversation_id,
            task_id=task_id,
            user_id=user_id,
        )

    async def resume(
        self,
        *,
        conversation_id: str,
        task_id: str,
        user_id: str,
        request_id: str,
        expected_checkpoint_revision: int,
    ) -> None:
        logger.info(
            "task resume requested",
            extra={"request_id": request_id, "task_id": task_id},
        )
        await self.repository.resume_task(
            conversation_id=conversation_id,
            task_id=task_id,
            user_id=user_id,
            expected_checkpoint_revision=expected_checkpoint_revision,
        )

    async def decide(
        self,
        *,
        conversation_id: str,
        task_id: str,
        operation_id: str,
        user_id: str,
        decision: str,
        arguments_digest: str,
        request_id: str,
    ) -> None:
        logger.info(
            "operation decision requested",
            extra={
                "request_id": request_id,
                "task_id": task_id,
                "operation_id": operation_id,
            },
        )
        await self.repository.decide_operation(
            conversation_id=conversation_id,
            task_id=task_id,
            operation_id=operation_id,
            user_id=user_id,
            decision=decision,
            arguments_digest=arguments_digest,
        )


__all__ = ["TaskService"]
