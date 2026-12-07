"""Provider-neutral model contract for one Research Agent decision."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Protocol

from agent_core.tools.registry import ToolSpec
from agent_core.context.builder import ChatModelContext
from agent_core.domain.citations import AnswerCitation

@dataclass(frozen=True)
class ModelToolCall:
    name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)



class ModelResponseError(RuntimeError):
    """The provider returned a response that cannot form one model turn."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        retryable: bool = True,
        partial_content: bool = False,
        usage: ModelUsage | None = None,
        http_status: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = str(reason).strip() or "invalid_response"
        self.retryable = bool(retryable)
        self.partial_content = bool(partial_content)
        self.usage = usage
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class ModelUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __post_init__(self) -> None:
        if min(self.prompt_tokens, self.completion_tokens, self.total_tokens) < 0:
            raise ValueError("model usage cannot be negative")
        if self.total_tokens < self.prompt_tokens + self.completion_tokens:
            raise ValueError("total tokens cannot be smaller than token parts")


@dataclass(frozen=True)
class ModelTurn:
    content: str = ""
    tool_calls: tuple[ModelToolCall, ...] = ()
    usage: ModelUsage | None = None
    citations: tuple[AnswerCitation, ...] = ()

    def __post_init__(self) -> None:
        if not self.content and not self.tool_calls:
            raise ValueError("model turn requires content or tool calls")


class ChatModel(Protocol):
    async def complete_text(
        self,
        *,
        system_prompt: str,
        user_input: str,
        max_output_tokens: int,
    ) -> str: ...

    async def respond(
        self,
        *,
        context: ChatModelContext,
        tool_specs: tuple[ToolSpec, ...],
        text_delta_callback: Callable[[str], Awaitable[None] | None] | None = None,
        timeout_seconds: float | None = None,
        max_output_tokens: int = 16_384,
    ) -> ModelTurn: ...


__all__ = [
    "ChatModel",
    "ModelResponseError",
    "ModelToolCall",
    "ModelTurn",
    "ModelUsage",
]
