"""Compact old Agent messages into recoverable working notes."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Protocol

from agent.context.builder import ChatContextBuilder
from agent.prompts.compaction import (
    RESEARCH_COMPACTION_SYSTEM_PROMPT,
    ResearchWorkingNotesModelOutput,
)
from domain.chat import ChatMessage


class CompactionModel(Protocol):
    async def complete_text(
        self,
        *,
        system_prompt: str,
        user_input: str,
        max_output_tokens: int,
    ) -> str: ...


class ContextCompactor:
    def __init__(self, model: CompactionModel) -> None:
        self.model = model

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
        raw = await self.model.complete_text(
            system_prompt=RESEARCH_COMPACTION_SYSTEM_PROMPT,
            user_input=json.dumps(payload, ensure_ascii=False),
            max_output_tokens=8_192,
        )
        notes = ResearchWorkingNotesModelOutput.model_validate_json(raw)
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
