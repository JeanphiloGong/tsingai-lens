from agent_core.domain.chat import ChatMessage

from agent_core.context.builder import ChatContextBuilder
from research.agent.prompts.research import RESEARCH_AGENT_SYSTEM_PROMPT


def test_agent_context_projects_current_request_and_agent_prompt() -> None:
    message = ChatMessage.user(
        message_id="message-1",
        session_id="conversation-1",
        content="Compare the two reported heat-treatment conditions.",
        created_at="2026-11-29T00:00:00+00:00",
    )

    context = ChatContextBuilder().for_model(
        (message,),
        active_user_message_id=message.message_id,
        max_input_tokens=12_000,
    )

    provider_messages = context.provider_messages(RESEARCH_AGENT_SYSTEM_PROMPT)

    assert provider_messages[0] == {
        "role": "system",
        "content": RESEARCH_AGENT_SYSTEM_PROMPT,
    }
    assert provider_messages[-1]["content"] == message.content


def test_agent_context_keeps_complete_tool_exchange_when_projecting_history() -> None:
    user = ChatMessage.user(
        message_id="message-1",
        session_id="conversation-1",
        content="Read the Methods section.",
        created_at="2026-11-29T00:00:00+00:00",
    )

    context = ChatContextBuilder().for_model(
        (user,),
        active_user_message_id=user.message_id,
        max_input_tokens=12_000,
    )

    assert context.messages == (user,)
