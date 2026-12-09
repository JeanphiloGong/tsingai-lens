"""Compact old Agent messages into recoverable working notes."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Protocol

from agent_core.context.builder import ChatContextBuilder
from agent_core.domain.chat import ChatMessage
from pydantic import BaseModel, ConfigDict, Field


DEFAULT_COMPACTION_SYSTEM_PROMPT = (
    "Maintain recoverable notes for the current task. Preserve scope, source "
    "identities, unresolved checks, and next actions. Do not answer the user.\n"
    "OUTPUT_SCHEMA"
)


class WorkingCheckModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1, max_length=1200)
    conditions: str = Field(max_length=1000)
    basis_message_ids: list[str] = Field(min_length=1, max_length=16)
    unresolved: str = Field(max_length=1000)


class WorkingNotesModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str = Field(min_length=1, max_length=1500)
    checks: list[WorkingCheckModelOutput] = Field(max_length=16)
    next_actions: list[str] = Field(max_length=8)


class CompactionModel(Protocol):
    async def respond_json(
        self,
        *,
        system_prompt: str,
        user_input: str,
        max_output_tokens: int,
    ) -> str: ...


class ContextCompactor:
    def __init__(
        self,
        model: CompactionModel,
        *,
        system_prompt: str = DEFAULT_COMPACTION_SYSTEM_PROMPT,
    ) -> None:
        self.model = model
        self.system_prompt = system_prompt

    async def compact(
        self,
        *,
        active_request: ChatMessage,
        archived_messages: Iterable[ChatMessage],
        previous_summary: str,
        previous_message_ids: tuple[str, ...] = (),
    ) -> tuple[str, tuple[str, ...]]:
        archived = tuple(archived_messages)
        allowed_ids = {
            *previous_message_ids,
            *(message.message_id for message in archived),
        }
        payload = {
            "active_request": ChatContextBuilder.model_message(active_request),
            "previous_summary": previous_summary,
            "archived_messages": [
                {
                    "message_id": message.message_id,
                    "record": ChatContextBuilder.model_message(message),
                }
                for message in archived
            ],
        }
        raw = await self.model.respond_json(
            system_prompt=self.system_prompt,
            user_input=json.dumps(payload, ensure_ascii=False),
            max_output_tokens=8_192,
        )
        notes = WorkingNotesModelOutput.model_validate_json(raw)
        referenced_ids = {
            message_id
            for check in notes.checks
            for message_id in check.basis_message_ids
        }
        unknown_ids = referenced_ids - allowed_ids
        if unknown_ids:
            raise ValueError(
                "compaction notes reference messages outside the archived batch"
            )
        summary = json.dumps(
            notes.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")
        )
        return summary, tuple(
            dict.fromkeys((*previous_message_ids, *(message.message_id for message in archived)))
        )
