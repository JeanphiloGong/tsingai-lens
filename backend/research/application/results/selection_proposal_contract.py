"""Typed Research Agent arguments for Objective experiment selection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


LocalKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
]
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
]


class SelectionProposalEntry(BaseModel):
    """One model-selected slice of a response-local PaperExperiment."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    experiment_key: LocalKey
    outcome: str = Field(min_length=1, max_length=500)
    measurement_keys: list[LocalKey] = Field(default_factory=list, max_length=100)
    comparison_keys: list[LocalKey] = Field(default_factory=list, max_length=100)
    reason: str = Field(min_length=1, max_length=2000)
    missing_context: list[Note] = Field(default_factory=list, max_length=100)
    limitations: list[Note] = Field(default_factory=list, max_length=100)

    @field_validator("measurement_keys", "comparison_keys", "missing_context", "limitations")
    @classmethod
    def require_unique_values(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("duplicate entry")
        return values

    @model_validator(mode="after")
    def validate_references(self) -> "SelectionProposalEntry":
        if not self.measurement_keys and not self.comparison_keys:
            raise ValueError("choose at least one measurement or comparison")
        self.measurement_keys.sort()
        self.comparison_keys.sort()
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: Note
    limitations: list[Note] = Field(min_length=1, max_length=20)
    source_label: LocalKey | None = Field(
        default=None,
        description="A key from this document's screening.sources, such as S002. Omit when screening is null.",
    )
    experiment_key: LocalKey | None = Field(
        default=None, description="When screening is null, use the matching experiment's local key."
    )
    measurement_key: LocalKey | None = Field(
        default=None, description="Pair with experiment_key and copy this measurement's result_text into statement."
    )

    @model_validator(mode="after")
    def one_origin(self):
        if self.source_label:
            if self.experiment_key or self.measurement_key:
                raise ValueError("mixed observation sources")
        elif not self.experiment_key or not self.measurement_key:
            raise ValueError("missing observation source")
        return self


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: LocalKey
    status: Literal["selected", "excluded", "incomplete"]
    reason: Note
    observations: list[Observation] = Field(default_factory=list, max_length=100)


class SelectionProposalArguments(BaseModel):
    """The model-authored arguments for propose_objective_selection."""

    model_config = ConfigDict(extra="forbid")

    coverage: list[Coverage] = Field(min_length=1)
    selections: list[SelectionProposalEntry] = Field(max_length=100)

    @model_validator(mode="after")
    def require_distinct_selections(self) -> "SelectionProposalArguments":
        seen: set[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = set()
        for entry in self.selections:
            identity = (
                entry.experiment_key,
                entry.outcome,
                tuple(entry.measurement_keys),
                tuple(entry.comparison_keys),
            )
            if identity in seen:
                raise ValueError("duplicate selection")
            seen.add(identity)
        return self


def selection_proposal_digest(arguments: SelectionProposalArguments) -> str:
    payload = arguments.model_dump(mode="json", exclude_none=True)
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def selection_proposal_data(
    arguments: SelectionProposalArguments,
) -> dict[str, Any]:
    return {
        "status": "draft",
        "proposal_digest": selection_proposal_digest(arguments),
        "selection_count": len(arguments.selections),
        **arguments.model_dump(mode="json", exclude_none=True),
    }


def latest_selection_proposal(
    checkpoint: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return the latest successful selection proposal from a Task checkpoint."""

    for operation in reversed(tuple(checkpoint.get("operations", ()) or ())):
        if not isinstance(operation, Mapping):
            continue
        if (
            operation.get("name") != "propose_objective_selection"
            or operation.get("status") != "succeeded"
        ):
            continue
        result = operation.get("result")
        data = result.get("data") if isinstance(result, Mapping) else None
        if isinstance(data, Mapping) and data.get("status") == "draft":
            return dict(data)
    return None


__all__ = [
    "SelectionProposalArguments",
    "SelectionProposalEntry",
    "latest_selection_proposal",
    "selection_proposal_data",
    "selection_proposal_digest",
]
