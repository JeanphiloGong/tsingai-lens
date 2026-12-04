"""Structured Research Agent proposals for one Finding dimension."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


LocalKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
]
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
]


class FindingSynthesisEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    selection_keys: list[LocalKey] = Field(min_length=1, max_length=100)
    statement: str = Field(min_length=1, max_length=3000)
    attribution_scope: Literal[
        "isolated_effect",
        "joint_effect",
        "association_only",
        "descriptive_only",
    ]
    synthesis_status: Literal[
        "single_study",
        "agreement",
        "conflict",
        "condition_dependent",
        "insufficient_confirmation",
    ]
    certainty: float = Field(ge=0, le=1)
    limitations: list[Note] = Field(default_factory=list, max_length=100)

    @field_validator("selection_keys", "limitations")
    @classmethod
    def require_unique_values(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("duplicate entry")
        return values

    @model_validator(mode="after")
    def validate_scope(self) -> "FindingSynthesisEntry":
        self.selection_keys.sort()
        if len(self.selection_keys) == 1 and self.synthesis_status != "single_study":
            raise ValueError("one selection requires single_study")
        if len(self.selection_keys) > 1 and self.synthesis_status == "single_study":
            raise ValueError("multiple selections cannot be single_study")
        if self.attribution_scope == "isolated_effect" and len(self.selection_keys) < 1:
            raise ValueError("isolated_effect requires selected experiments")
        return self


class FindingSynthesisArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    syntheses: list[FindingSynthesisEntry] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def require_distinct_dimension_proposals(self) -> "FindingSynthesisArguments":
        statements = [entry.statement.casefold() for entry in self.syntheses]
        if len(statements) != len(set(statements)):
            raise ValueError("duplicate Finding synthesis proposal")
        return self


def finding_synthesis_digest(arguments: FindingSynthesisArguments) -> str:
    payload = arguments.model_dump(mode="json", exclude_none=True)
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def finding_synthesis_data(arguments: FindingSynthesisArguments) -> dict[str, Any]:
    return {
        "status": "draft",
        "proposal_digest": finding_synthesis_digest(arguments),
        "syntheses": arguments.model_dump(mode="json")["syntheses"],
    }


def latest_finding_synthesis(
    checkpoint: dict[str, Any],
) -> dict[str, Any] | None:
    for operation in reversed(tuple(checkpoint.get("operations", ()) or ())):
        if not isinstance(operation, dict):
            continue
        if (
            operation.get("name") != "propose_finding_synthesis"
            or operation.get("status") != "succeeded"
        ):
            continue
        result = operation.get("result")
        data = result.get("data") if isinstance(result, dict) else None
        if isinstance(data, dict) and data.get("status") == "draft":
            return dict(data)
    return None


__all__ = [
    "FindingSynthesisArguments",
    "FindingSynthesisEntry",
    "finding_synthesis_data",
    "finding_synthesis_digest",
    "latest_finding_synthesis",
]
