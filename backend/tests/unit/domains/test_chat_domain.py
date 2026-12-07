from __future__ import annotations

from agent_core.domain.chat import ChatMessageRole, ToolResultStatus

import json

from dataclasses import asdict, replace

import pytest

from conversation.controllers.schemas import SourceContextRequest

from agent_core.domain.chat import (
    ChatMessage,
    ChatResourceRef,
    ChatSourceContext,
    ChatToolRequest,
    ChatToolResult,
)


def test_ordered_requests_preserve_order_and_reject_gaps_and_duplicates() -> None:
    first = ChatToolRequest("call-1", "read_source", {"document_id": "paper-1"}, 0)
    second = ChatToolRequest("call-2", "read_source", {"document_id": "paper-2"}, 1)
    message = ChatMessage.assistant_tool_calls(
        message_id="msg-1", session_id="chat-1", content="",
        created_at="2026-09-08T00:00:00+00:00", tool_calls=(first, second),
    )
    assert message.tool_calls == (first, second)
    for bad in (replace(second, position=2), replace(second, tool_call_id="call-1")):
        with pytest.raises(ValueError):
            replace(message, tool_calls=(first, bad))
    with pytest.raises(ValueError):
        replace(message, tool_call_id="call-1")


def test_prepared_assistant_text_keeps_its_original_format() -> None:
    content = "  strength-A / strength-a / 001\n    indented result\n"

    message = ChatMessage.assistant(
        message_id="message-A", session_id="chat-A", content=content,
        created_at="2026-10-29T00:00:00+00:00",
    )

    assert message.content == content


def test_tool_result_failure_requires_public_error_code() -> None:
    with pytest.raises(ValueError, match="failed tool result requires error_code"):
        ChatToolResult(
            tool_call_id="call-1",
            status=ToolResultStatus.FAILED,
        )


def test_queued_tool_result_requires_a_traceable_resource() -> None:
    with pytest.raises(ValueError, match="queued tool result requires a resource"):
        ChatToolResult(
            tool_call_id="call-1",
            status=ToolResultStatus.QUEUED,
        )

    queued = ChatToolResult(
        tool_call_id="call-1",
        status=ToolResultStatus.QUEUED,
        resource_refs=(
            ChatResourceRef(
                resource_type="objective_analysis",
                resource_id="objective-1:1",
            ),
        ),
    )

    assert queued.resource_refs[0].resource_id == "objective-1:1"


def test_tool_result_message_preserves_paired_scientific_result() -> None:
    payload = {"items": ["paper-1"]}
    result = ChatToolResult(
        tool_call_id="call-1",
        status=ToolResultStatus.SUCCEEDED,
        data=payload,
        resource_refs=(
            ChatResourceRef(
                resource_type="document",
                resource_id="paper-1",
            ),
        ),
    )
    message = ChatMessage(
        message_id="msg-3",
        session_id="chat-1",
        role=ChatMessageRole.TOOL,
        content=json.dumps(
            asdict(result),
            ensure_ascii=True,
            separators=(",", ":"),
        ),
        created_at="2026-08-19T00:00:00+00:00",
        tool_call_id=result.tool_call_id,
        tool_result=result,
    )

    assert result.data == {"items": ["paper-1"]}
    assert message.tool_result == result
    assert message.tool_call_id == "call-1"




def test_user_message_preserves_traceable_source_context() -> None:
    source_context = ChatSourceContext(
        resource_ref=ChatResourceRef(
            resource_type="source",
            resource_id="doc-1:results",
            href=(
                "/workspaces/col-1/documents/doc-1"
                "?view=parsed-paper&source_ref=results&page=3"
            ),
        ),
        workspace_id="col-1",
        document_id="doc-1",
        document_title="Paper A",
        source_kind="text_window",
        source_ref="results",
        page=3,
        quote="Conductivity improved to 12 mS/cm under EIS.",
        heading_path="Results",
        source_digest="a" * 64,
    )
    message = ChatMessage.user(
        message_id="msg-source",
        session_id="chat-1",
        content="Explain what this result means.",
        created_at="2026-08-31T00:00:00+00:00",
        source_contexts=(source_context,),
    )

    assert message.source_contexts == (source_context,)
    assert message.source_contexts[0].quote == "Conductivity improved to 12 mS/cm under EIS."


def test_source_context_request_rejects_an_invalid_source_digest() -> None:
    with pytest.raises(ValueError, match="source_digest"):
        SourceContextRequest(
            resource_ref={"resource_type": "source", "resource_id": "doc-1:results"},
            workspace_id="col-1",
            document_id="doc-1",
            document_title="Paper A",
            source_kind="text_window",
            source_ref="results",
            page=3,
            quote="Conductivity improved to 12 mS/cm under EIS.",
            source_digest="not-a-digest",
        )


def test_source_context_requires_a_matching_stable_source_reference() -> None:
    with pytest.raises(ValueError, match="resource identity"):
        ChatSourceContext(
            resource_ref=ChatResourceRef(
                resource_type="source",
                resource_id="doc-1:another-source",
            ),
            workspace_id="col-1",
            document_id="doc-1",
            document_title="Paper A",
            source_kind="text_window",
            source_ref="results",
            page=3,
            quote="Conductivity improved to 12 mS/cm under EIS.",
            heading_path="Results",
        )
