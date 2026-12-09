from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from infra.identity.client import SESSION_COOKIE_NAME
from infra.persistence.postgres.models.chat import AgentTaskMessageORM, AgentTaskORM
from infra.persistence.postgres.models.conversation import ConversationORM, MessageORM
from infra.persistence.postgres.models.training_data import TrainingDataCandidateORM
from infra.persistence.postgres.models.workspace import WorkspaceORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from main import app


pytestmark = pytest.mark.anyio


class _TrainingDataIdentity:
    def __init__(self, allowed: bool = True):
        self.allowed = allowed

    async def check(self, token: str | None, permission_code: str) -> bool:
        return self.allowed and token == "fixture:training-detail"

    async def resolve_session(self, token: str | None) -> dict[str, str]:
        if token != "fixture:training-detail":
            raise RuntimeError("authentication_required")
        return {"user_id": "training-detail-user", "email": "training-detail@example.test"}


async def _seed_candidates(postgres_session_factory, user_id: str) -> None:
    now = datetime.now(UTC)
    async with postgres_session_factory.begin() as db:
        db.add(
            WorkspaceORM(
                workspace_id="training-detail-workspace",
                owner_user_id=user_id,
                name="Training Detail",
                status="idle",
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            ConversationORM(
                conversation_id="training-detail-conversation",
                user_id=user_id,
                workspace_id="training-detail-workspace",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            MessageORM(
                message_id="training-detail-question",
                conversation_id="training-detail-conversation",
                role="user",
                content="Compare the sources.",
                created_at=now,
            )
        )
        await db.flush()
        conversation_task = AgentTaskORM(
                task_id="training-detail-conversation-task",
                session_id="training-detail-conversation",
                trigger_kind="user_message",
                trigger_message_id="training-detail-question",
                final_message_id=None,
                status="running",
                checkpoint_revision=2,
                checkpoint={"messages": [], "operations": []},
                started_at=now,
                updated_at=now,
                finished_at=now,
        )
        db.add(conversation_task)
        await db.flush()
        db.add(
            MessageORM(
                message_id="training-detail-conversation-answer",
                conversation_id="training-detail-conversation",
                role="assistant",
                content="The conditions differ.",
                parent_message_id="training-detail-question",
                produced_by_task_id="training-detail-conversation-task",
                citations=[
                    {"document_id": "doc-1", "source_ref": "source-1"}
                ],
                created_at=now,
            )
        )
        await db.flush()
        conversation_task.final_message_id = "training-detail-conversation-answer"
        conversation_task.status = "completed"
        await db.flush()
        db.add(
            AgentTaskMessageORM(
                entry_id="training-detail-conversation-tool",
                task_id="training-detail-conversation-task",
                sequence=1,
                checkpoint_revision=1,
                kind="tool_result",
                operation_id="training-detail-operation",
                tool_name="read_source",
                summary="Read Methods",
                safe_output="api_key=fixture-secret researcher@example.test",
                artifacts=[
                    {
                        "artifact_id": "artifact-1",
                        "kind": "figure",
                        "title": "Methods figure",
                        "href": "/workspaces/training-detail-workspace/documents/doc-1",
                    }
                ],
            )
        )
        db.add(
            AgentTaskMessageORM(
                entry_id="training-detail-conversation-final",
                task_id="training-detail-conversation-task",
                sequence=2,
                checkpoint_revision=2,
                kind="final_message_ref",
                message_id="training-detail-conversation-answer",
            )
        )
        db.add(
            TrainingDataCandidateORM(
                candidate_id="training-detail-conversation-candidate",
                task_id="training-detail-conversation-task",
                output_id="training-detail-conversation-answer",
                processing_revision=1,
                status="ready",
                normalized_payload={
                    "messages": [
                        {
                            "message_id": "training-detail-question",
                            "role": "user",
                            "content": "Compare the sources.",
                            "created_at": now.isoformat(),
                        },
                        {
                            "message_id": "training-detail-conversation-answer",
                            "role": "assistant",
                            "content": "The conditions differ.",
                            "created_at": now.isoformat(),
                        },
                    ],
                    "tools": [{"arguments": {"secret": "hidden"}}],
                    "citations": [
                        {"document_id": "doc-1", "source_ref": "source-1"}
                    ],
                },
                feedback=[],
                annotation={},
                decision={"status": "eligible"},
                redactions=[],
                exclusions=[],
                completed_at=now,
                task_family="evidence_qa",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            WorkItemORM(
                work_item_id="training-detail-work-item",
                workspace_id="training-detail-workspace",
                title="Research detail",
                kind="objective_research",
                status="completed",
                current_stage="completed",
                document_ids=[],
                input_revision_ids=[],
                output_revision_ids=[],
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add(
            AgentTaskORM(
                task_id="training-detail-research-task",
                work_item_id="training-detail-work-item",
                work_item_revision=0,
                trigger_kind="research_stage",
                final_message_id=None,
                status="completed",
                checkpoint_revision=2,
                checkpoint={
                    "messages": [
                        {
                            "message_id": "training-detail-research-answer",
                            "role": "assistant",
                            "content": "The research result is bounded.",
                        }
                    ],
                    "operations": [],
                    "transcript": [
                        {
                            "entry_id": "training-detail-research-tool",
                            "sequence": 1,
                            "kind": "tool_result",
                            "operation_id": "research-operation",
                            "tool_name": "search_sources",
                            "summary": "Found Sources",
                            "safe_output": "Three papers matched.",
                            "artifacts": [],
                        }
                    ],
                },
                started_at=now,
                updated_at=now,
                finished_at=now,
            )
        )
        await db.flush()
        db.add(
            TrainingDataCandidateORM(
                candidate_id="training-detail-research-candidate",
                task_id="training-detail-research-task",
                output_id="training-detail-research-answer",
                processing_revision=1,
                status="ready",
                normalized_payload={
                    "messages": [
                        {
                            "message_id": "training-detail-research-answer",
                            "role": "assistant",
                            "content": "The research result is bounded.",
                        }
                    ],
                    "tools": [],
                    "citations": [],
                },
                feedback=[],
                annotation=None,
                decision={"status": "eligible"},
                redactions=[],
                exclusions=[],
                completed_at=now,
                task_family="research_stage",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            TrainingDataCandidateORM(
                candidate_id="training-detail-mismatch-candidate",
                task_id="training-detail-conversation-task",
                output_id="missing-output",
                processing_revision=1,
                status="ready",
                normalized_payload={"messages": [], "tools": [], "citations": []},
                feedback=[],
                annotation=None,
                decision={"status": "eligible"},
                redactions=[],
                exclusions=[],
                completed_at=now,
                task_family="evidence_qa",
                created_at=now,
                updated_at=now,
            )
        )


async def test_candidate_detail_projects_conversation_and_research_traces(
    postgres_session_factory, monkeypatch
):
    import infra.identity.client as identity_client

    await _seed_candidates(postgres_session_factory, "training-detail-user")
    monkeypatch.setattr(identity_client, "Client", _TrainingDataIdentity())
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={SESSION_COOKIE_NAME: "fixture:training-detail"},
    ) as client:
        conversation = await client.get(
            "/api/v1/sft/candidates/training-detail-conversation-candidate"
        )
        research = await client.get(
            "/api/v1/sft/candidates/training-detail-research-candidate"
        )
        mismatch = await client.get(
            "/api/v1/sft/candidates/training-detail-mismatch-candidate"
        )

    assert conversation.status_code == 200
    conversation_data = conversation.json()["data"]
    assert conversation_data["messages"][1]["role"] == "assistant"
    assert conversation_data["operations"][0]["summary"] == "Read Methods"
    assert conversation_data["operations"][0]["safe_output"] == (
        "[REDACTED_SECRET] [REDACTED_EMAIL]"
    )
    assert conversation_data["operations"][0]["artifacts"][0]["kind"] == "figure"
    assert "arguments" not in conversation_data["operations"][0]

    assert research.status_code == 200
    assert research.json()["data"]["operations"][0]["name"] == "search_sources"

    assert mismatch.status_code == 200
    assert mismatch.json()["data"]["code"] == "candidate_not_found"
