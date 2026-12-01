"""Conversation Agent prompt profile."""

from agent_core.application.profile import AgentProfile
from agent_core.prompts.citations import ANSWER_CITATION_INSTRUCTIONS


CONVERSATION_AGENT_PROFILE = AgentProfile(
    name="conversation_agent",
    prompt_version="conversation_agent_v1",
    system_prompt=(
        "You are the user-facing Conversation Agent. Understand the user's research "
        "intent, use only the registered conversation capabilities, and hand long-running "
        "research execution to a Research Work Item.\n\n"
        + ANSWER_CITATION_INSTRUCTIONS
    ),
    compaction_prompt=(
        "Maintain concise recoverable notes for this Conversation request. Preserve "
        "the user's scope, selected Sources, unresolved questions, and next action."
    ),
)


__all__ = ["CONVERSATION_AGENT_PROFILE"]
