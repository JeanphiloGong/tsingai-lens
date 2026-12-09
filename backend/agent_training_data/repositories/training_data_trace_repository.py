"""Read completed Agent traces for offline training-data processing."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_training_data.common.trace import CompletedTaskTrace
from infra.persistence.postgres.models.chat import (
    AgentOperationORM,
    AgentTaskMessageORM,
    AgentTaskORM,
)
from infra.persistence.postgres.models.conversation import MessageORM
from infra.persistence.postgres.models.conversation import MessageFeedbackORM


class TrainingDataTraceRepository:
    async def load_current_feedback(
        self, db: AsyncSession, *, output_id: str
    ) -> tuple[dict, ...]:
        rows = (
            await db.scalars(
                select(MessageFeedbackORM).where(
                    MessageFeedbackORM.message_id == output_id
                )
            )
        ).all()
        return tuple(
            {
                "feedback_id": row.feedback_id,
                "user_id": row.user_id,
                "output_id": row.message_id,
                "rating": row.rating,
                "reason": row.reason,
                "comment": row.comment,
                "response_digest": row.response_digest,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        )
    async def load_completed_output(
        self,
        db: AsyncSession,
        *,
        task_id: str,
        output_id: str,
    ) -> CompletedTaskTrace | None:
        task = await db.scalar(
            select(AgentTaskORM).where(
                AgentTaskORM.task_id == task_id,
                AgentTaskORM.status == "completed",
            )
        )
        if task is None or task.finished_at is None:
            return None
        if task.session_id is not None:
            return await self._load_conversation_trace(
                db, task=task, output_id=output_id
            )
        return self._load_research_trace(task, output_id=output_id)

    async def _load_conversation_trace(
        self, db: AsyncSession, *, task: AgentTaskORM, output_id: str
    ) -> CompletedTaskTrace | None:
        output = await db.scalar(
            select(MessageORM).where(
                MessageORM.conversation_id == task.session_id,
                MessageORM.message_id == output_id,
                MessageORM.produced_by_task_id == task.task_id,
                MessageORM.role == "assistant",
            )
        )
        if output is None or task.final_message_id != output_id:
            return None
        messages = (
            await db.scalars(
                select(MessageORM)
                .where(MessageORM.conversation_id == task.session_id)
                .order_by(MessageORM.created_at, MessageORM.message_id)
            )
        ).all()
        operations = (
            await db.scalars(
                select(AgentOperationORM)
                .where(AgentOperationORM.task_id == task.task_id)
                .order_by(AgentOperationORM.created_at, AgentOperationORM.operation_id)
            )
        ).all()
        transcript_rows = (
            await db.scalars(
                select(AgentTaskMessageORM)
                .where(AgentTaskMessageORM.task_id == task.task_id)
                .order_by(AgentTaskMessageORM.sequence)
            )
        ).all()
        return CompletedTaskTrace(
            task_id=task.task_id,
            output_id=output_id,
            messages=tuple(
                {
                    "message_id": item.message_id,
                    "role": item.role,
                    "content": item.content,
                    "source_contexts": item.source_contexts,
                    "citations": item.citations,
                    "created_at": item.created_at.isoformat(),
                }
                for item in messages
            ),
            operations=tuple(
                {
                    "operation_id": item.operation_id,
                    "name": item.name,
                    "arguments": item.arguments,
                    "status": item.status,
                    "result": item.result,
                    "error_code": item.error_code,
                }
                for item in operations
            ),
            tool_results=tuple(
                {"operation_id": item.operation_id, "result": item.result}
                for item in operations
                if item.result is not None
            ),
            citations=tuple(output.citations or ()),
            completed_at=task.finished_at,
            task_family=task.trigger_kind,
            origin="conversation",
            transcript=tuple(_transcript_item(row) for row in transcript_rows),
        )

    @staticmethod
    def _load_research_trace(
        task: AgentTaskORM, *, output_id: str
    ) -> CompletedTaskTrace | None:
        messages = tuple(task.checkpoint.get("messages") or ())
        output = next(
            (item for item in messages if item.get("message_id") == output_id), None
        )
        if output is None or output.get("role") != "assistant":
            return None
        operations = tuple(task.checkpoint.get("operations") or ())
        return CompletedTaskTrace(
            task_id=task.task_id,
            output_id=output_id,
            messages=messages,
            operations=operations,
            tool_results=tuple(
                {"operation_id": item.get("operation_id"), "result": item.get("result")}
                for item in operations
                if item.get("result") is not None
            ),
            citations=tuple(output.get("citations") or ()),
            completed_at=task.finished_at,
            task_family=task.trigger_kind,
            origin="research",
            transcript=tuple(task.checkpoint.get("transcript") or ()),
        )


def _transcript_item(row: AgentTaskMessageORM) -> dict[str, object]:
    return {
        "entry_id": row.entry_id,
        "sequence": row.sequence,
        "kind": row.kind,
        "operation_id": row.operation_id,
        "tool_name": row.tool_name,
        "summary": row.summary,
        "safe_output": row.safe_output,
        "output_truncated": row.output_truncated,
        "artifacts": row.artifacts or [],
        "message_id": row.message_id,
    }


training_data_trace_repository = TrainingDataTraceRepository()

__all__ = ["TrainingDataTraceRepository", "training_data_trace_repository"]
