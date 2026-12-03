from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final



EVALUATION_TARGET_LAYERS: Final[frozenset[str]] = frozenset({"core", "goal"})
EVALUATION_LAYERS: Final[frozenset[str]] = frozenset(
    {"source", "core_extraction", "core_normalization", "goal", "unknown"}
)
EVALUATION_FAILURE_TYPES: Final[frozenset[str]] = frozenset(
    {
        "missing_gold_item",
        "extra_prediction",
        "numeric_value_mismatch",
        "unit_mismatch",
        "evidence_trace_missing",
        "comparison_value_mismatch",
        "comparison_direction_mismatch",
        "missing_required_finding",
        "forbidden_overclaim",
        "evidence_not_grounded",
    }
)


@dataclass(frozen=True)
class EvaluationGoldSet:
    gold_id: str
    workspace_id: str
    version: str
    target_layer: str
    metric_profile: str
    description: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class EvaluationGoldItem:
    gold_item_id: str
    gold_id: str
    document_id: str
    family: str
    item_key: str
    payload: dict[str, Any]
    evidence_refs: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class EvaluationPredictionItem:
    item_id: str
    document_id: str
    family: str
    item_key: str
    payload: dict[str, Any]
    source_refs: tuple[dict[str, Any], ...] = ()
    confidence: float | None = None


@dataclass(frozen=True)
class EvaluationPredictionSnapshot:
    snapshot_id: str
    workspace_id: str
    target_layer: str
    fact_source: str
    system_context: dict[str, Any]
    artifact_counts: dict[str, int]
    items: tuple[EvaluationPredictionItem, ...]


@dataclass(frozen=True)
class EvaluationScore:
    score_id: str
    evaluation_run_id: str
    family: str
    metric: str
    value: float
    numerator: float | None = None
    denominator: float | None = None
    document_id: str | None = None


@dataclass(frozen=True)
class EvaluationFailure:
    failure_id: str
    evaluation_run_id: str
    document_id: str
    family: str
    failure_type: str
    likely_layer: str
    severity: str
    gold_item_id: str | None
    prediction_item_id: str | None
    gold: dict[str, Any] | None
    prediction: dict[str, Any] | None
    reason: str | None = None
    source_refs: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class EvaluationRun:
    evaluation_run_id: str
    workspace_id: str
    gold_id: str
    prediction_snapshot_id: str
    target_layer: str
    fact_source: str
    metric_profile: str
    status: str
    summary: dict[str, Any]
    scores: tuple[EvaluationScore, ...] = ()
    failures: tuple[EvaluationFailure, ...] = ()
