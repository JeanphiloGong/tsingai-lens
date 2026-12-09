from datetime import UTC, datetime

from agent_training_data.common.redaction import redact_and_validate
from agent_training_data.common.trace import NormalizedTrace


def test_redaction_removes_secrets_and_records_invalid_citations():
    candidate = redact_and_validate(
        NormalizedTrace(
            task_id="task-1",
            output_id="output-1",
            messages=(
                {
                    "message_id": "message-1",
                    "role": "assistant",
                    "content": "Contact alice@example.com with api_key=secret-value.",
                },
            ),
            tools=(),
            citations=({"document_id": "doc-1"},),
            completed_at=datetime.now(UTC),
            task_family="task_completed",
            origin="conversation",
        )
    )

    content = candidate.payload["messages"][0]["content"]
    assert "secret-value" not in content
    assert "alice@example.com" not in content
    assert {item["kind"] for item in candidate.redactions} == {"secret", "email"}
    assert candidate.exclusions == (
        {"code": "invalid_citation", "detail": "missing document_id or source_ref"},
    )
