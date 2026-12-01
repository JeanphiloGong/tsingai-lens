"""Provider-neutral SFT annotation response parsing."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Literal

from agent_core.application.model import ModelTurn
from agent_training_data.sft.annotation import TaskAnnotation
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class AnnotationModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    satisfaction: Literal[
        "strongly_positive",
        "positive",
        "neutral",
        "negative",
        "strongly_negative",
        "unknown",
    ]
    task_family: str = Field(min_length=1, max_length=128)
    task_tags: list[str] = Field(min_length=1, max_length=12)
    confidence: float = Field(ge=0, le=1)
    evidence_refs: list[str] = Field(min_length=1, max_length=8)
    reason: str = Field(min_length=1, max_length=1200)


AnnotationCall = Callable[[str, str], Awaitable[ModelTurn]]


class AnnotationResponseInvalid(ValueError):
    """The model returned non-conforming annotation JSON."""


async def annotate(
    call: AnnotationCall,
    *,
    system_prompt: str,
    user_prompt: str,
) -> TaskAnnotation:
    turn = await call(system_prompt, user_prompt)
    try:
        payload = AnnotationModelOutput.model_validate(json.loads(turn.content))
    except (TypeError, ValueError, json.JSONDecodeError, ValidationError) as exc:
        raise AnnotationResponseInvalid("annotation response does not match schema") from exc
    return TaskAnnotation(
        satisfaction=payload.satisfaction,
        task_family=payload.task_family,
        task_tags=tuple(payload.task_tags),
        confidence=payload.confidence,
        evidence_refs=tuple(payload.evidence_refs),
        reason=payload.reason,
    )
