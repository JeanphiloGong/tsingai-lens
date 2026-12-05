"""Finding judgments derived from Objective selections and comparison groups."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from research.domain.scientific_fact import ScientificContext

FINDING_ASSERTION_STRENGTHS: Final[frozenset[str]] = frozenset(
    {"causal", "associative", "descriptive"}
)
FINDING_SYNTHESIS_STATUSES: Final[frozenset[str]] = frozenset(
    {"single_study", "agreement", "conflict", "condition_dependent", "insufficient_confirmation"}
)
FINDING_ORIGINS: Final[frozenset[str]] = frozenset(
    {"system_generated", "human_authored", "agent_authored", "hybrid"}
)


@dataclass(frozen=True)
class FindingMechanismRelation:
    source_term: str
    relation_type: str
    target_term: str
    direction: str | None
    assertion_strength: Literal["causal", "associative", "descriptive"]


@dataclass(frozen=True)
class Finding:
    workspace_id: str
    objective_id: str
    analysis_version: int
    finding_id: str
    statement: str
    factors: tuple[str, ...]
    outcome: str
    direction: Literal[
        "increase", "decrease", "improve", "worsen", "changed", "no_change", "mixed", "unknown"
    ]
    assertion_strength: Literal["causal", "associative", "descriptive"]
    attribution_scope: str
    synthesis_status: Literal[
        "single_study", "agreement", "conflict", "condition_dependent", "insufficient_confirmation"
    ]
    certainty: float
    display_rank: int
    mechanisms: tuple[FindingMechanismRelation, ...]
    scientific_context: ScientificContext
    limitations: tuple[str, ...]
    selection_ids: tuple[str, ...]
    comparison_group_ids: tuple[str, ...] = ()
    origin: Literal["system_generated", "human_authored", "agent_authored", "hybrid"] = "system_generated"
    source_analysis_version: int | None = None
    parent_finding_id: str | None = None
    created_by_user_id: str | None = None
    created_by_tool_call_id: str | None = None
    created_at: datetime | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not all((self.workspace_id, self.objective_id, self.finding_id, self.statement, self.outcome)):
            raise ValueError("finding requires scoped identity and one outcome")
        if len(self.finding_id) > 128:
            raise ValueError("finding ID exceeds 128 characters")
        if self.analysis_version < 1:
            raise ValueError("finding requires positive analysis_version")
        if not self.selection_ids:
            raise ValueError("finding requires experiment selections")
        normalized = [_normalize_term(value) for value in self.factors]
        if not normalized or any(not value for value in normalized) or len(normalized) != len(set(normalized)):
            raise ValueError("finding factors must be non-empty and unique")
        if self.attribution_scope == "not_attributable":
            raise ValueError("Finding requires attributable scientific content")
        if not math.isfinite(self.certainty) or not 0 <= self.certainty <= 1:
            raise ValueError("finding certainty must be between 0 and 1")
        if self.display_rank < 0:
            raise ValueError("finding display_rank cannot be negative")
        if self.attribution_scope == "isolated_effect" and len(self.factors) != 1:
            raise ValueError("isolated-effect Finding requires one factor")
        if self.attribution_scope == "joint_effect" and len(self.factors) < 2:
            raise ValueError("joint-effect Finding requires multiple factors")
        if self.assertion_strength == "causal" and self.attribution_scope != (
            "isolated_effect"
        ):
            raise ValueError("causal Finding requires isolated-effect attribution")
        if self.attribution_scope == "descriptive_only" and (
            self.assertion_strength != "descriptive"
        ):
            raise ValueError("descriptive Finding requires descriptive assertion")
        if self.origin == "system_generated":
            if (
                self.created_by_user_id
                or self.created_by_tool_call_id
                or self.parent_finding_id
            ):
                raise ValueError(
                    "system-generated Finding cannot have human author provenance"
                )
        else:
            if self.source_analysis_version is None:
                raise ValueError("authored Finding requires source_analysis_version")
            if self.source_analysis_version >= self.analysis_version:
                raise ValueError("authored Finding source must be an older version")
            if not self.created_by_user_id or self.created_at is None:
                raise ValueError("authored Finding requires creator and creation time")
            if self.origin == "agent_authored" and not self.created_by_tool_call_id:
                raise ValueError(
                    "agent-authored Finding requires tool-call provenance"
                )
        if self.origin == "hybrid" and not self.parent_finding_id:
            raise ValueError("hybrid Finding requires parent_finding_id")
        if self.origin in {"human_authored", "agent_authored"} and (
            self.parent_finding_id is not None
        ):
            raise ValueError("authored Finding cannot have a parent Finding")
        if self.parent_finding_id == self.finding_id:
            raise ValueError("Finding cannot derive from itself")

    @property
    def key(self) -> tuple[str, str, int, str]:
        return (self.workspace_id, self.objective_id, self.analysis_version, self.finding_id)

    def validate_experiment_support(self, experiment_ids: frozenset[str]) -> None:
        if len(experiment_ids) > 1 and not self.comparison_group_ids:
            raise ValueError("cross-paper Finding requires a comparison group")
        if len(experiment_ids) == 1 and self.synthesis_status == "agreement":
            raise ValueError("agreement Finding requires independent experiment selections")
        if len(experiment_ids) == 1 and self.synthesis_status != "single_study":
            raise ValueError("one experiment selection must be marked single_study")
        if len(experiment_ids) > 1 and self.synthesis_status == "single_study":
            raise ValueError("multiple experiment selections cannot be single_study")


_J_PER_CUBIC_MM_RE = re.compile(
    r"\bj\s*/\s*mm\s*(?:\^\s*)?(?:3|\u00b3)\b",
    re.IGNORECASE,
)
_VARIABLE_UNIT_SUFFIX_RE = re.compile(
    r"\s*\((?:%|[a-zA-Z\u00b5\u03bc\u00b0]+"
    r"(?:\s*/\s*[a-zA-Z0-9\u00b5\u03bc\u00b0]+)?"
    r"(?:\s*[-^]?\s*[0-9]+)?)\)\s*$"
)


def _normalize_term(value: str | None) -> str:
    text = value.strip() if value is not None else ""
    text = _VARIABLE_UNIT_SUFFIX_RE.sub("", text)
    text = _J_PER_CUBIC_MM_RE.sub("J/mm3", text)
    parts = "".join(
        character.lower() if character.isalnum() else " "
        for character in text
    ).split()
    normalized: list[str] = []
    for part in parts:
        if len(part) > 5 and part.endswith("ing"):
            part = part[:-3]
            if len(part) >= 2 and part[-1] == part[-2]:
                part = part[:-1]
            elif part.endswith("c"):
                part = f"{part}e"
        if len(part) > 4 and part.endswith("ies"):
            part = f"{part[:-3]}y"
        elif len(part) > 3 and part.endswith("s"):
            part = part[:-1]
        if part:
            normalized.append(part)
    return " ".join(normalized)


def directions_contradict(direction: str, observed_direction: str) -> bool:
    pairs = {
        "increase": {"decrease", "no_change"},
        "decrease": {"increase", "no_change"},
        "improve": {"worsen", "no_change"},
        "worsen": {"improve", "no_change"},
        "changed": {"no_change"},
        "no_change": {"increase", "decrease", "improve", "worsen", "changed"},
    }
    return observed_direction in pairs.get(direction, set())


__all__ = [
    "FINDING_ASSERTION_STRENGTHS",
    "FINDING_ORIGINS",
    "FINDING_SYNTHESIS_STATUSES",
    "Finding",
    "FindingMechanismRelation",
    "directions_contradict",
]
