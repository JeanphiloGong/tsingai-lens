"""Research Agent prompt profile."""

from agent_core.application.profile import AgentProfile
from research.agent.prompts.research import (
    RESEARCH_AGENT_PROMPT_VERSION,
    RESEARCH_AGENT_SYSTEM_PROMPT,
)
from research.agent.prompts.compaction import RESEARCH_COMPACTION_SYSTEM_PROMPT


RESEARCH_AGENT_PROFILE = AgentProfile(
    name="research_agent",
    prompt_version=RESEARCH_AGENT_PROMPT_VERSION,
    system_prompt=RESEARCH_AGENT_SYSTEM_PROMPT,
    compaction_prompt=RESEARCH_COMPACTION_SYSTEM_PROMPT,
)


__all__ = ["RESEARCH_AGENT_PROFILE"]
