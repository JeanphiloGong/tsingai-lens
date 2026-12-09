"""Structured SFT annotation and deterministic training routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Satisfaction = Literal[
    "strongly_positive",
    "positive",
    "neutral",
    "negative",
    "strongly_negative",
    "unknown",
]
DecisionStatus = Literal["eligible", "review_required", "rejected"]


@dataclass(frozen=True)
class TaskAnnotation:
    satisfaction: Satisfaction
    task_family: str
    task_tags: tuple[str, ...]
    confidence: float
    evidence_refs: tuple[str, ...]
    reason: str

    def __post_init__(self) -> None:
        if not self.task_family or not self.task_tags or not self.evidence_refs:
            raise ValueError("annotation classification and evidence are required")
        if not 0 <= self.confidence <= 1:
            raise ValueError("annotation confidence must be between 0 and 1")
        if not self.reason:
            raise ValueError("annotation reason is required")


@dataclass(frozen=True)
class TrainingDecision:
    status: DecisionStatus
    eligible: bool
    reason: str
    rule_version: str


def decide(
    *,
    exclusions: list[dict],
    annotation: TaskAnnotation,
    feedback: tuple[dict, ...],
) -> TrainingDecision:
    if exclusions:
        return TrainingDecision("rejected", False, "candidate_excluded", "sft-v2")
    if annotation.confidence < 0.6:
        return TrainingDecision(
            "review_required", False, "low_confidence_annotation", "sft-v2"
        )
    if any(item.get("rating") == "not_helpful" for item in feedback):
        return TrainingDecision(
            "review_required", False, "negative_user_feedback", "sft-v2"
        )
    return TrainingDecision("eligible", True, "annotation_rules_passed", "sft-v2")
