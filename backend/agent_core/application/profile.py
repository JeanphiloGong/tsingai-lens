"""Runtime profile supplied by an Agent composition root."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentProfile:
    name: str
    system_prompt: str
    prompt_version: str
    compaction_prompt: str = "Maintain recoverable notes for the current task without inventing facts."


DEFAULT_AGENT_PROFILE = AgentProfile(
    name="agent_core",
    system_prompt="You are an execution agent. Follow the supplied task context and tool contracts.",
    prompt_version="agent_core_default",
)


__all__ = ["AgentProfile", "DEFAULT_AGENT_PROFILE"]
