"""Response models used only by the research-objective route module."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ConfirmationStatus = Literal["candidate", "confirmed"]


ObjectiveOrigin = Literal["system_discovered", "chat_assisted"]


ScopeClassification = Literal[
    "likely_relevant",
    "needs_inspection",
    "confidently_out_of_scope",
]


class ObjectiveListSummaryResponse(BaseModel):
    objective_id: str
    rank: int = Field(..., ge=1)
    question: str
    material_scope: list[str] = Field(default_factory=list)
    variables: list[str] = Field(default_factory=list)
    outcomes: list[str] = Field(default_factory=list)
    requested_comparator: str | None = None
    seed_document_ids: list[str] = Field(default_factory=list)
    origin: ObjectiveOrigin = "system_discovered"
    confirmation_status: ConfirmationStatus
    active_analysis_version: int | None = None
    published_analysis_version: int | None = None


class ObjectiveDetailResponse(BaseModel):
    workspace_id: str
    objective_id: str
    question: str
    material_scope: list[str] = Field(default_factory=list)
    variables: list[str] = Field(default_factory=list)
    outcomes: list[str] = Field(default_factory=list)
    mechanisms: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    requested_comparator: str | None = None
    seed_document_ids: list[str] = Field(default_factory=list)
    excluded_document_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    reason: str | None = None
    source_relationship_ids: list[str] = Field(default_factory=list)
    parent_objective_id: str | None = None
    parent_analysis_version: int | None = Field(default=None, ge=1)
    derivation_basis: list[dict[str, Any]] = Field(default_factory=list)
    confirmation_status: ConfirmationStatus
    active_analysis_version: int | None = None
    published_analysis_version: int | None = None
    origin: ObjectiveOrigin = "system_discovered"
    created_at: str | None = None
    updated_at: str | None = None


class PaginatedObjectiveListResponse(BaseModel):
    workspace_id: str
    objectives: list[ObjectiveListSummaryResponse] = Field(default_factory=list)
    offset: int = Field(..., ge=0)
    limit: int | None = Field(default=None, ge=1)
    total: int = Field(..., ge=0)


class ObjectiveScopeCountsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    likely_relevant: int = Field(..., ge=0)
    needs_inspection: int = Field(..., ge=0)
    confidently_out_of_scope: int = Field(..., ge=0)


class DocumentScopeReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str
    classification: ScopeClassification
    reason: str
    doc_role: str
    map_status: str
    matched_support_refs: list[str] = Field(default_factory=list)
    is_seed: bool = False


class ObjectiveScopeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    objective_id: str
    counts: ObjectiveScopeCountsResponse
    recommended_document_ids: list[str] = Field(default_factory=list)
    review_document_ids: list[str] = Field(default_factory=list)
    excluded_document_ids: list[str] = Field(default_factory=list)
    decisions: list[DocumentScopeReviewResponse] = Field(default_factory=list)
