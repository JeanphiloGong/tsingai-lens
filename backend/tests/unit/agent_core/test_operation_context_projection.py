import json

from agent_core.context.builder import (
    full_operation_context,
    operation_messages_for_model,
    project_lineage,
)
from agent_core.domain.models import Operation
from agent_core.runtime.task_execution import (
    compaction_watermark_tokens,
    resolve_context_window_tokens,
)
from research.agent.context_projection import research_operation_context


def _operation(index: int, *, status: str = "succeeded") -> Operation:
    return Operation(
        operation_id=f"op-{index}",
        task_id="task-1",
        name="read_source",
        arguments_digest=f"digest-{index}",
        status=status,
        arguments={
            "document_id": "paper-a",
            "source_ref": f"source-{index}",
            "content": "large argument " * 100,
        },
        result={
            "status": status,
            "data": {
                "document_id": "paper-a",
                "source_ref": f"source-{index}",
                "source_digest": f"source-digest-{index}",
                "content": "large result " * 100,
            },
            "error_code": "draft_invalid" if status == "failed" else None,
        },
    )


def test_context_budget_uses_connection_value_and_named_default():
    class Connection:
        context_window_tokens = None

    assert resolve_context_window_tokens(Connection()) == 200_000
    assert compaction_watermark_tokens(200_000) == 130_000
    Connection.context_window_tokens = 65_536
    assert resolve_context_window_tokens(Connection()) == 65_536


def test_operation_messages_keep_identity_when_rendering_full_context():
    messages = operation_messages_for_model(full_operation_context((_operation(1),)))

    assert messages[0]["role"] == "assistant"
    assert messages[1]["role"] == "tool"
    result = json.loads(messages[1]["content"])
    assert result["operation_id"] == "op-1"
    assert result["arguments_digest"] == "digest-1"


def test_research_projection_compacts_old_success_and_keeps_failed_operation():
    operations = tuple(
        [_operation(0), _operation(1, status="failed")]
        + [_operation(index) for index in range(2, 8)]
    )

    records = research_operation_context(operations, compact=True)

    assert "content" not in records[0].arguments
    assert "content" not in records[0].result["data"]
    assert records[0].arguments["source_ref"] == "source-0"
    assert records[1].arguments["content"]
    assert records[1].result["error_code"] == "draft_invalid"
    assert records[-1].arguments["content"]
    assert operations[0].arguments["content"]
    assert operations[0].result["data"]["content"]


def test_project_lineage_bounds_nested_values_and_lists():
    projected = project_lineage(
        {
            "source_ref": "methods-3",
            "content": "ignored",
            "items": [{"source_id": str(index), "content": "ignored"} for index in range(20)],
        }
    )

    assert projected == {
        "source_ref": "methods-3",
        "items": [{"source_id": str(index)} for index in range(12)],
    }
