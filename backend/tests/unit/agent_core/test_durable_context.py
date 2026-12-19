import json

import pytest

from agent_core.context.compaction import ContextCompactor
from agent_core.context.builder import ChatModelContext
from agent_core.context.derived import derive_execution_plan, derive_prior_reading_summary
from agent_core.context.state import ContextState
from agent_core.domain.models import Operation
from agent_core.domain.chat import ChatMessage


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _operation(
    operation_id: str,
    name: str,
    *,
    data: dict[str, object],
    version: str = "1",
) -> Operation:
    return Operation(
        operation_id=operation_id,
        task_id="task-1",
        name=name,
        arguments_digest="a" * 64,
        status="succeeded",
        result={
            "tool_call_id": f"call-{operation_id}",
            "status": "succeeded",
            "data": {**data, "plan_version": version} if name == "update_execution_plan" else data,
        },
    )


def test_context_state_round_trips_checkpoint_shape():
    state = ContextState(
        working_summary="Paper A was read.",
        compacted_message_ids=("msg-1", "msg-2"),
        execution_plan={"plan_id": "plan-1", "status": "in_progress"},
        prior_reading_summary='[{"source_ref":"methods"}]',
    )

    assert ContextState.from_checkpoint(state.to_checkpoint()) == state
    assert ContextState.from_checkpoint(None) == ContextState()


def test_context_state_derives_current_step_and_exposes_it_to_model():
    state = ContextState(
        execution_plan={
            "plan_id": "plan-1",
            "steps": [
                {"step_id": "methods", "status": "completed"},
                {"step_id": "results", "status": "in_progress"},
            ],
        }
    )

    restored = ContextState.from_checkpoint(state.to_checkpoint())
    assert restored.current_step == "results"
    messages = ChatModelContext(
        (),
        execution_plan=restored.execution_plan,
        current_step=restored.current_step,
    ).provider_messages("system")
    assert '"current_step": "results"' in messages[-1]["content"]


def test_derived_state_ignores_malformed_plan_versions():
    operations = (
        _operation(
            "op-plan-valid",
            "update_execution_plan",
            data={"plan": {"plan_id": "plan-1", "status": "in_progress"}},
            version="1",
        ),
        _operation(
            "op-plan-invalid",
            "update_execution_plan",
            data={"plan": {"plan_id": "plan-2", "status": "completed"}},
            version="unknown",
        ),
    )

    assert derive_execution_plan(operations) == {
        "plan_id": "plan-1",
        "status": "in_progress",
    }


def test_derived_state_reads_chat_tool_result_data():
    operations = (
        _operation(
            "op-plan-1",
            "update_execution_plan",
            data={
                "plan": {"plan_id": "plan-1", "status": "in_progress"},
            },
            version="1",
        ),
        _operation(
            "op-plan-2",
            "update_execution_plan",
            data={
                "plan": {"plan_id": "plan-1", "status": "completed"},
            },
            version="2",
        ),
        _operation(
            "op-read",
            "read_source",
            data={
                "complete_source": True,
                "document_id": "doc-a",
                "source_ref": "methods",
                "source_digest": "digest-a",
                "page": 8,
                "message_id": "msg-read",
            },
        ),
    )

    assert derive_execution_plan(operations) == {
        "plan_id": "plan-1",
        "status": "completed",
    }
    reading = json.loads(derive_prior_reading_summary(operations))
    assert reading == [{
        "operation_id": "op-read",
        "document_id": "doc-a",
        "source_ref": "methods",
        "source_digest": "digest-a",
        "page": 8,
        "message_id": "msg-read",
    }]


class FixtureCompactionModel:
    def __init__(self, *, basis_message_id: str):
        self.basis_message_id = basis_message_id

    async def respond_json(self, *, system_prompt, user_input, max_output_tokens):
        assert "OUTPUT_SCHEMA" in system_prompt
        assert max_output_tokens == 8192
        return json.dumps({
            "scope": "same research question",
            "checks": [{
                "statement": "Paper A reports a 30-minute hold.",
                "conditions": "same material and process",
                "basis_message_ids": [self.basis_message_id],
                "unresolved": "Paper B remains unread",
            }],
            "next_actions": ["read Paper B methods"],
        })


async def test_compactor_returns_summary_and_exact_message_coverage():
    message = ChatMessage.user(
        message_id="msg-read",
        session_id="conversation-1",
        content="Paper A reports a 30-minute hold.",
        created_at="2026-11-30T00:00:00+00:00",
    )
    summary, message_ids = await ContextCompactor(
        FixtureCompactionModel(basis_message_id="msg-read")
    ).compact(
        active_request=message,
        archived_messages=(message,),
        previous_summary="",
    )

    assert "30-minute hold" in summary
    assert message_ids == ("msg-read",)


async def test_compactor_rejects_unknown_basis_message():
    message = ChatMessage.user(
        message_id="msg-read",
        session_id="conversation-1",
        content="Paper A reports a 30-minute hold.",
        created_at="2026-11-30T00:00:00+00:00",
    )
    with pytest.raises(ValueError, match="outside the archived batch"):
        await ContextCompactor(
            FixtureCompactionModel(basis_message_id="missing-message")
        ).compact(
            active_request=message,
            archived_messages=(message,),
            previous_summary="",
        )
