"""Preserve write attempts and distinguish Fork copies from new execution."""

import json

import pytest
from psycopg.types.json import Jsonb

from agent_core.domain.models import digest_arguments
from scripts.review_legacy_writes import review


@pytest.mark.parametrize("postgres_sync_engine", ["b71000000006"], indirect=True)
def test_audit_follows_the_original_write_and_requires_every_parent(postgres_sync_engine):
    # Seed the historical physical fields before the retirement migration drops them.
    with postgres_sync_engine.begin() as connection:
        db = connection.connection.driver_connection
        db.execute("""
            INSERT INTO workspaces (workspace_id, owner_user_id, name, status, created_at, updated_at)
            VALUES ('lab', 'owner', 'Lab', 'idle', now(), now());
            INSERT INTO chat_conversations (conversation_id, workspace_id, user_id, created_at, updated_at,
                                            root_session_id, parent_session_id, fork_position, fork_message_id)
            VALUES ('main', 'lab', 'owner', now(), now(), 'main', NULL, NULL, NULL),
                   ('child', 'lab', 'owner', now(), now(), 'main', 'main', 1, 'main-anchor'),
                   ('leaf', 'lab', 'owner', now(), now(), 'main', 'child', 1, 'child-anchor');
            INSERT INTO chat_messages (message_id, conversation_id, position, role, content, created_at)
            SELECT conversation_id || '-message', conversation_id, 0, 'assistant', 'private answer', now()
            FROM chat_conversations;
            INSERT INTO chat_messages (message_id, conversation_id, position, role, content, created_at)
            SELECT conversation_id || '-anchor', conversation_id, 1, 'user', 'private question', now()
            FROM chat_conversations;
            INSERT INTO chat_messages (message_id, conversation_id, position, role, content, created_at)
            VALUES ('pending-msg', 'leaf', 2, 'assistant', '', now());
            INSERT INTO research_objectives (workspace_id, objective_id, rank, origin, payload, created_at, updated_at)
            VALUES ('lab', 'question', 1, 'system_discovered',
                    '{"objective_id":"question","collection_id":"lab","confirmation_status":"confirmed"}', now(), now());
            INSERT INTO objective_analyses (workspace_id, objective_id, analysis_version, status, payload,
                                            created_at, updated_at)
            VALUES ('lab', 'question', 1, 'failed',
                    '{"objective_id":"question","collection_id":"lab","analysis_version":1,"status":"failed"}',
                    now(), now());
        """)
        args = {"objective_id": "question", "document_ids": ["private input"]}
        digest = digest_arguments(args)
        db.execute("""
            INSERT INTO chat_tool_calls (tool_call_id, session_id, assistant_message_id, name, position,
                arguments, arguments_digest, risk, status, decision_user_id, decision_arguments_digest,
                decided_at, started_at, finished_at, result_status, result_data)
            SELECT conversation_id || '-call', conversation_id, conversation_id || '-message',
                   'start_objective_analysis', 0, %s, %s, 'write', 'succeeded', 'owner', %s,
                   now(), now(), now(), 'queued',
                   '{"objective_id":"question","analysis":{"analysis_version":1,"status":"queued"}}'
            FROM chat_conversations
        """, (Jsonb(args), digest, digest))
        db.execute("""
            INSERT INTO chat_tool_calls (tool_call_id, session_id, assistant_message_id, name, position,
                                          arguments, arguments_digest, risk, status)
            VALUES ('pending', 'leaf', 'pending-msg', 'confirm_objective', 0, %s, %s, 'write', 'approval_required')
        """, (Jsonb(args), digest))

    with postgres_sync_engine.connect() as connection:
        db = connection.connection.driver_connection
        db.execute("SET TRANSACTION READ ONLY")
        baseline = review(db)
        assert review(db) == baseline
        assert baseline["counts"] == {"queued_analysis_failed": 3, "pending_approval": 1}
        assert baseline["distinct_queued_versions"] == 1 and baseline["fork_copies"] == 2
        assert baseline["requires_review"] == ["pending"]
        assert {r["tool_call_id"]: r["copied_from_call_id"] for r in baseline["calls"]} == {
            "main-call": None, "child-call": "main-call", "leaf-call": "main-call", "pending": None,
        }
        assert "private" not in json.dumps(baseline) and "owner" not in json.dumps(baseline)
        assert db.execute("SELECT count(*) FROM agent_operations").fetchone() == (0,)
        db.rollback()

    with postgres_sync_engine.begin() as connection:
        db = connection.connection.driver_connection
        for change, expected in (
            ("UPDATE chat_tool_calls SET decision_user_id = 'other' WHERE status = 'succeeded'", 3),
            ("UPDATE chat_tool_calls SET arguments_digest = repeat('0',64) WHERE status = 'succeeded'", 3),
            ("UPDATE chat_tool_calls SET result_status = 'unknown' WHERE status = 'succeeded'", 3),
            ("UPDATE chat_messages SET content = 'different' WHERE message_id = 'child-message'", 2),
            ("UPDATE chat_conversations SET fork_message_id = 'missing' WHERE conversation_id = 'child'", 2),
            ("UPDATE chat_conversations SET user_id = 'other' WHERE conversation_id = 'child'", 2),
            ("UPDATE chat_tool_calls SET started_at = now() WHERE tool_call_id = 'pending'", 1),
            ("UPDATE objective_analyses SET payload = '{}'", 3),
            ("UPDATE objective_analyses SET status = 'running'", 3),
            ("DELETE FROM objective_analyses", 3),
        ):
            with connection.begin_nested() as savepoint:
                db.execute(change)
                result = review(db)
                assert result["counts"]["needs_reconciliation"] == expected, change
                assert len(result["calls"]) == 4
                savepoint.rollback()
        assert review(db) == baseline
        db.execute("UPDATE alembic_version SET version_num = 'wrong'")
        with pytest.raises(ValueError, match="b71000000006"):
            review(db)
