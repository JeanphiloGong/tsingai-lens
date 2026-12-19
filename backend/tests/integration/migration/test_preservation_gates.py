"""Exercise the deployed upgrade boundaries against their original columns."""

from argparse import Namespace
from hashlib import sha256

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from conversation.feedback.repository import FeedbackRepository, FeedbackTargetInvalid
from conversation.repositories.conversation_repository import ConversationRepository


def upgrade(connection, revision, *options):
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    config.cmd_opts = Namespace(x=list(options))
    command.upgrade(config, revision)


@pytest.mark.parametrize("postgres_sync_engine", ["20261210_0120"], indirect=True)
def test_source_identity_and_pipeline_archive_gates(postgres_sync_engine):
    with postgres_sync_engine.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO workspaces (workspace_id, owner_user_id, name, status, created_at, updated_at)
            VALUES ('lab', 'owner', 'Lab', 'idle', now(), now());
            INSERT INTO documents (workspace_id, document_id, filename, storage_key, sha256,
                                   status, size_bytes, document_order, created_at, updated_at)
            VALUES ('lab', 'doc', 'a.txt', 'lab/input/a.txt', repeat('a', 64),
                    'ready', 10, 1, now(), now());
            INSERT INTO document_preparations (document_id, source_fingerprint, artifact_json,
                                               profile_json, created_at, updated_at)
            VALUES ('doc', 'source', '{"document":{"document_id":"other"}}',
                    '{"profile_fingerprint":"profile","source_fingerprint":"source"}', now(), now());
            INSERT INTO pipeline_runs (run_id, workspace_id, pipeline_name, scope_type, scope_id,
                                       mode, status, record_json, created_at, updated_at)
            VALUES ('old-run', 'lab', 'document_preparation', 'document', 'doc', 'full',
                    'completed', '{"warnings":["missing pages"]}', now(), now());
        """)
        with pytest.raises(RuntimeError, match="conflicting prepared document"):
            with conn.begin_nested():
                upgrade(conn, "20261211_0121")
        assert "status" not in {c["name"] for c in inspect(conn).get_columns("document_preparations")}
        conn.exec_driver_sql("""
            UPDATE document_preparations SET artifact_json = '{"document":{"document_id":"doc"}}'
        """)
        upgrade(conn, "20261211_0121")
        assert conn.exec_driver_sql("""
            SELECT status, progress_percent, preparation_fingerprint, source_fingerprint
            FROM document_preparations
        """).one() == ("ready", 100, "profile", "source")
        with pytest.raises(RuntimeError, match="PipelineRun archive"):
            with conn.begin_nested():
                upgrade(conn, "20261211_0122")
        assert conn.exec_driver_sql("SELECT record_json FROM pipeline_runs").scalar_one() == {
            "warnings": ["missing pages"]
        }
        upgrade(conn, "head", "pipeline_history_archived=true")
        assert not inspect(conn).has_table("pipeline_runs")
        assert conn.exec_driver_sql("SELECT agent_permission_mode FROM workspaces").scalar_one() == "confirm"


@pytest.mark.parametrize("postgres_sync_engine", ["20261216_0129"], indirect=True)
def test_older_retirement_gets_empty_archive_without_inventing_results(postgres_sync_engine):
    with postgres_sync_engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE objective_legacy_archive")
        upgrade(conn, "head")
        assert conn.exec_driver_sql("SELECT count(*) FROM objective_legacy_archive").scalar_one() == 0


@pytest.mark.anyio
async def test_verified_pre_task_rating_is_read_only_and_bound_to_the_original(postgres_session_factory):
    async with postgres_session_factory.begin() as db:
        await db.execute(text("""
            INSERT INTO workspaces (workspace_id, owner_user_id, name, status, created_at, updated_at)
            VALUES ('lab', 'owner', 'Lab', 'idle', now(), now());
            INSERT INTO chat_conversations (conversation_id, workspace_id, user_id, created_at, updated_at)
            VALUES ('thread', 'lab', 'owner', now(), now());
            INSERT INTO chat_messages (message_id, conversation_id, role, content, created_at)
            VALUES ('answer', 'thread', 'assistant', 'Measured strength.', now());
            UPDATE chat_conversations SET current_message_id = 'answer';
        """))
        await db.execute(text("""
            INSERT INTO chat_message_feedback
                (feedback_id, conversation_id, message_id, user_id, rating, response_digest, created_at, updated_at)
            VALUES ('rating', 'thread', 'answer', 'owner', 'helpful', :digest, now(), now())
        """), {"digest": sha256(b"Measured strength.").hexdigest()})
    repo = ConversationRepository()
    scope = dict(conversation_id="thread", user_id="owner")
    item, = (await repo.read_current_path(**scope)).items
    assert not item.can_rate and item.my_feedback.rating == "helpful"
    with pytest.raises(FeedbackTargetInvalid):
        await FeedbackRepository().delete_feedback(**scope, message_id="answer")
    async with postgres_session_factory.begin() as db:
        await db.execute(text("UPDATE chat_messages SET content = 'Another answer.'"))
    item, = (await repo.read_current_path(**scope)).items
    assert not item.can_rate and item.my_feedback is None
