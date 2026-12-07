from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from agent_core.repositories.agent_task_repository import AgentTaskRepository
from conversation.feedback.repository import FeedbackRepository
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
from infra.persistence.postgres.models.training_data import (
    TrainingDataFeedbackEventORM,
    TrainingDataJobORM,
)
from infra.persistence.postgres.models.workspace import WorkspaceORM


pytestmark = pytest.mark.anyio


async def test_feedback_changes_enqueue_ordered_jobs(
    postgres_session_factory, identity_subjects
):
    owner = await identity_subjects.create_subject(email="training-feedback@example.test")
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="training-feedback-workspace",
                owner_user_id=owner["user_id"],
                name="Training Feedback",
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            ConversationORM(
                conversation_id="training-feedback-conversation",
                user_id=owner["user_id"],
                workspace_id="training-feedback-workspace",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            MessageORM(
                message_id="training-feedback-question",
                conversation_id="training-feedback-conversation",
                role="user",
                content="Compare these sources.",
                created_at=now,
            )
        )

    repository = AgentTaskRepository()
    async with postgres_session_factory.begin() as db:
        await repository.insert_accepted_task(
            db,
            task_id="training-feedback-task",
            conversation_id="training-feedback-conversation",
            trigger_message_id="training-feedback-question",
            user_id=owner["user_id"],
        )
    await repository.write_checkpoint_bundle(
        task_id="training-feedback-task",
        expected_revision=0,
        message={
            "message_id": "training-feedback-answer",
            "parent_message_id": "training-feedback-question",
            "role": "assistant",
            "content": "The sources are comparable.",
        },
        operation=None,
        step={
            "step_id": "training-feedback-step",
            "sequence": 0,
            "name": "answer",
            "status": "completed",
            "checkpoint": {},
        },
        checkpoint={"messages": []},
        status="completed",
    )

    feedback = FeedbackRepository()
    await feedback.upsert_feedback(
        conversation_id="training-feedback-conversation",
        message_id="training-feedback-answer",
        user_id=owner["user_id"],
        rating="helpful",
        reason=None,
        comment=None,
    )
    await feedback.upsert_feedback(
        conversation_id="training-feedback-conversation",
        message_id="training-feedback-answer",
        user_id=owner["user_id"],
        rating="not_helpful",
        reason="incomplete",
        comment="Missing the conditions.",
    )
    await feedback.delete_feedback(
        conversation_id="training-feedback-conversation",
        message_id="training-feedback-answer",
        user_id=owner["user_id"],
    )

    async with postgres_session_factory() as db:
        events = (
            await db.scalars(
                select(TrainingDataFeedbackEventORM)
                .where(
                    TrainingDataFeedbackEventORM.output_id == "training-feedback-answer"
                )
                .order_by(TrainingDataFeedbackEventORM.feedback_revision)
            )
        ).all()
        jobs = (
            await db.scalars(
                select(TrainingDataJobORM)
                .where(
                    TrainingDataJobORM.output_id == "training-feedback-answer",
                    TrainingDataJobORM.job_type == "feedback_changed",
                )
                .order_by(TrainingDataJobORM.trigger_revision)
            )
        ).all()

    assert [event.feedback_revision for event in events] == [1, 2, 3]
    assert [event.action for event in events] == ["upsert", "upsert", "delete"]
    assert [job.trigger_revision for job in jobs] == [1, 2, 3]
    assert all(job.status == "queued" for job in jobs)
