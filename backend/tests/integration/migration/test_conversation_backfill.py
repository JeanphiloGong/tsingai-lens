from datetime import UTC, datetime
from hashlib import sha256

import pytest
from sqlalchemy import literal_column, select, text

from sqlalchemy.orm import load_only
from infra.persistence.postgres.models.conversation import (
    ConversationORM,
    MessageFeedbackORM,
    MessageORM,
)
from scripts.backfill_conversations import backfill_conversation


pytestmark = [
    pytest.mark.anyio,
    pytest.mark.parametrize("postgres_sync_engine", ["b71000000006"], indirect=True),
]


async def _seed_cutover(db, workspace_id, owner_id, conversation_id, now):
    # Later ORM versions require Workspace policy and Work Item columns.
    await db.execute(text("""
        INSERT INTO workspaces (workspace_id, owner_user_id, name, status, created_at, updated_at)
        VALUES (:workspace, :owner, 'Migration V2', 'idle', :now, :now)
    """), {"workspace": workspace_id, "owner": owner_id, "now": now})
    await db.execute(text("""
        INSERT INTO chat_conversations (conversation_id, workspace_id, user_id, created_at, updated_at)
        VALUES (:conversation, :workspace, :owner, :now, :now)
    """), {"conversation": conversation_id, "workspace": workspace_id, "owner": owner_id, "now": now})


async def test_backfill_is_idempotent_and_preserves_feedback(
    postgres_session_factory,
):
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        await _seed_cutover(db, "migration-v2-workspace", "migration-v2-owner", "migration-v2-conversation", now)
        await db.execute(text("""
            INSERT INTO chat_messages
                (message_id, conversation_id, position, role, content, source_contexts, created_at)
            VALUES (:message_id, :conversation_id, :position, :role, :content,
                    CAST(:source_contexts AS jsonb), :created_at)
        """), [
            {'message_id': "migration-v2-question", 'conversation_id': "migration-v2-conversation", 'position': 0, 'role': "user", 'content': "Compare the papers.", 'source_contexts': '[{"document_id": "paper-a"}]', 'created_at': now},
            {'message_id': "migration-v2-answer-1", 'conversation_id': "migration-v2-conversation", 'position': 1, 'role': "assistant", 'content': "First answer.", 'source_contexts': '[]', 'created_at': now},
            {'message_id': "migration-v2-answer-2", 'conversation_id': "migration-v2-conversation", 'position': 2, 'role': "assistant", 'content': "Second answer.", 'source_contexts': '[]', 'created_at': now},
        ])
        await db.flush()
        db.add(
            MessageFeedbackORM(
                feedback_id="migration-v2-feedback",
                conversation_id="migration-v2-conversation",
                message_id="migration-v2-answer-2",
                user_id="migration-v2-owner",
                rating="helpful",
                response_digest=sha256(b"Second answer.").hexdigest(),
                created_at=now,
                updated_at=now,
            )
        )

    async with postgres_session_factory() as db:
        first = await backfill_conversation(db, "migration-v2-conversation")
    async with postgres_session_factory() as db:
        second = await backfill_conversation(db, "migration-v2-conversation")

    assert first.unresolved == []
    assert second.unresolved == []
    async with postgres_session_factory() as db:
        messages = (
            await db.scalars(
                select(MessageORM).options(load_only(MessageORM.parent_message_id))
                .where(MessageORM.conversation_id == "migration-v2-conversation")
                .order_by(literal_column("chat_messages.position"))
            )
        ).all()
        conversation = await db.get(ConversationORM, "migration-v2-conversation", options=[
            load_only(ConversationORM.current_message_id, ConversationORM.path_revision, ConversationORM.updated_at)
        ])
        assert conversation.updated_at == now
        assert second.updated_message_count == 0
        feedback = await db.get(MessageFeedbackORM, "migration-v2-feedback")

    assert [message.parent_message_id for message in messages] == [
        None,
        "migration-v2-question",
        "migration-v2-answer-1",
    ]
    assert conversation.current_message_id == "migration-v2-answer-2"
    assert conversation.path_revision == 3
    assert feedback.response_digest == sha256(b"Second answer.").hexdigest()


async def test_backfill_reports_non_contiguous_history(postgres_session_factory):
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        await _seed_cutover(db, "migration-v2-gap-workspace", "migration-v2-gap-owner", "migration-v2-gap-conversation", now)
        await db.execute(text("""
            INSERT INTO chat_messages
                (message_id, conversation_id, position, role, content, source_contexts, created_at)
            VALUES (:message_id, :conversation_id, :position, :role, :content,
                    CAST(:source_contexts AS jsonb), :created_at)
        """), [
            {'message_id': "migration-v2-gap-question", 'conversation_id': "migration-v2-gap-conversation", 'position': 0, 'role': "user", 'content': "Question", 'created_at': now, 'source_contexts': '[]'},
            {'message_id': "migration-v2-gap-answer", 'conversation_id': "migration-v2-gap-conversation", 'position': 2, 'role': "assistant", 'content': "Answer", 'created_at': now, 'source_contexts': '[]'},
        ])

    async with postgres_session_factory() as db:
        report = await backfill_conversation(db, "migration-v2-gap-conversation")

    assert report.unresolved == [
        {
            "kind": "conversation",
            "record_id": "migration-v2-gap-conversation",
            "reason": "message position is not zero-contiguous",
        }
    ]
