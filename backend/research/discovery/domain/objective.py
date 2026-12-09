"""Research Objective discovery records and lineage rules."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha1
from typing import Any, Final, Iterable, Mapping

from research.discovery.domain.paper_map import (
    PaperResearchMap,
    PaperResearchRelationship,
    PaperResearchScope,
    PaperResearchSignal,
    PaperResearchSourceRef,
    PaperSourceUnitCoverage,
    PaperSourceUnitCoverageStatus,
    PreparedDocumentInput,
    build_paper_research_relationship,
    build_paper_research_scope,
    build_paper_research_scope_id,
    build_paper_research_signal,
)
from research.discovery.domain.review_map import ReviewKnowledgeItem, ReviewSynthesisMap
from research.domain.objective import ResearchObjective


_QUESTION_SIGNAL_TERMS: Final[tuple[str, ...]] = (
    "how ",
    "what ",
    "which ",
    "why ",
    "whether ",
    "does ",
    "do ",
    "is ",
    "are ",
    "can ",
    "affect",
    "effect",
    "impact",
    "influence",
    "compare",
    "comparison",
    "relationship",
    "versus",
    " vs ",
    "optimize",
    "improve",
)
_SLUG_NON_WORD_PATTERN = re.compile(r"[^a-z0-9]+")


class PaperStudyDispositionStatus(StrEnum):
    PENDING = "pending"
    PROMOTED = "promoted"
    REJECTED = "rejected"


@dataclass(frozen=True)
class PaperStudyDisposition:
    """Workspace-level accounting result for one paper-study relationship."""

    document_id: str
    study_id: str
    relationship_id: str
    status: PaperStudyDispositionStatus
    objective_id: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (self.document_id, self.study_id, self.relationship_id)
        ):
            raise ValueError(
                "paper study disposition requires document, study, and relationship ids"
            )
        if self.status is PaperStudyDispositionStatus.PROMOTED:
            if not self.objective_id:
                raise ValueError("promoted paper study disposition requires objective_id")
            if self.reason:
                raise ValueError("promoted paper study disposition cannot have a reason")
        elif self.status is PaperStudyDispositionStatus.REJECTED:
            if self.objective_id:
                raise ValueError("rejected paper study disposition cannot link an objective")
            if not self.reason:
                raise ValueError("rejected paper study disposition requires a reason")
        elif self.objective_id or self.reason:
            raise ValueError("pending paper study disposition cannot have a result")



@dataclass(frozen=True)
class ObjectiveFactSet:
    """Current candidate Objective discovery result for selected documents."""

    research_objectives_ready: bool = False
    document_inputs: tuple[PreparedDocumentInput, ...] = ()
    research_objectives: tuple[ResearchObjective, ...] = ()
    study_dispositions: tuple[PaperStudyDisposition, ...] = ()

    def __post_init__(self) -> None:
        document_ids = [item.document_id for item in self.document_inputs]
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("objective discovery document inputs must be unique")
        relationship_keys = {
            (item.document_id, item.study_id, item.relationship_id)
            for item in self.study_dispositions
        }
        relationship_ids = {
            relationship_id
            for _document_id, _study_id, relationship_id in relationship_keys
        }
        if len(relationship_ids) != len(relationship_keys):
            raise ValueError("paper study relationship ids must be workspace-unique")
        disposition_keys = [
            (item.document_id, item.study_id, item.relationship_id)
            for item in self.study_dispositions
        ]
        if len(disposition_keys) != len(set(disposition_keys)):
            raise ValueError("paper study relationship was accounted for more than once")
        input_document_ids = set(document_ids)
        disposition_document_ids = {item.document_id for item in self.study_dispositions}
        if disposition_document_ids - input_document_ids:
            raise ValueError("study disposition belongs to an unselected document")
        if not self.research_objectives_ready:
            if any(
                item.status is not PaperStudyDispositionStatus.PENDING
                for item in self.study_dispositions
            ):
                raise ValueError("an unready objective fact set can only be pending")
            return
        if any(
            item.status is PaperStudyDispositionStatus.PENDING
            for item in self.study_dispositions
        ):
            raise ValueError("ready objective facts cannot contain pending relationships")
        objectives_by_id = {
            objective.objective_id: objective for objective in self.research_objectives
        }
        if len(objectives_by_id) != len(self.research_objectives):
            raise ValueError("research objective ids must be unique")
        ranked = [objective.rank for objective in self.research_objectives]
        if ranked != list(range(1, len(self.research_objectives) + 1)):
            raise ValueError("ready research objectives require contiguous rank order")
        if self.research_objectives and all(
            objective.reading_sources for objective in self.research_objectives
        ):
            for objective in self.research_objectives:
                sources = objective.reading_sources
                source_documents = {item["document_id"] for item in sources}
                if not source_documents.issubset(input_document_ids):
                    raise ValueError("reading source belongs to an unselected document")
                if any(
                    not item.get("source_refs") or item.get("role") not in {"inspect", "background"}
                    for item in sources
                ):
                    raise ValueError("reading source requires role and Source references")
                inspect_documents = {
                    item["document_id"] for item in sources if item["role"] == "inspect"
                }
                if inspect_documents != set(objective.seed_document_ids):
                    raise ValueError("objective seeds must match inspect reading sources")
                relationship_ids = {
                    relationship_id
                    for item in sources
                    for relationship_id in item.get("relationship_ids", ())
                }
                if relationship_ids != set(objective.source_relationship_ids):
                    raise ValueError("objective relationships must match reading sources")
            return
        linked_dispositions: dict[str, list[PaperStudyDisposition]] = {}
        for disposition in self.study_dispositions:
            if disposition.objective_id is None:
                continue
            objective = objectives_by_id.get(disposition.objective_id)
            if objective is None:
                raise ValueError("study disposition references an unknown objective")
            if disposition.relationship_id not in objective.source_relationship_ids:
                raise ValueError("study disposition is missing from objective lineage")
            linked_dispositions.setdefault(disposition.objective_id, []).append(
                disposition
            )
        for objective in self.research_objectives:
            linked = linked_dispositions.get(objective.objective_id, [])
            if {item.relationship_id for item in linked} != set(
                objective.source_relationship_ids
            ):
                raise ValueError("objective lineage has a dangling relationship id")
            if not linked or any(
                item.status is not PaperStudyDispositionStatus.PROMOTED
                for item in linked
            ):
                raise ValueError("objective lineage requires promoted study relationships")
            if {item.document_id for item in linked} != set(
                objective.seed_document_ids
            ):
                raise ValueError(
                    "objective seed documents do not match study relationship lineage"
                )


def build_research_objective_id(
    *,
    question: str,
    material_scope: tuple[str, ...],
    variables: tuple[str, ...],
    outcomes: tuple[str, ...],
    mechanisms: tuple[str, ...],
    constraints: tuple[str, ...],
    requested_comparator: str | None,
    parent_objective_id: str | None = None,
    parent_analysis_version: int | None = None,
) -> str:
    normalized_question = (question.strip() or "unspecified").lower()
    slug = _SLUG_NON_WORD_PATTERN.sub("-", normalized_question).strip("-")
    if not slug:
        slug = "unspecified"
    identity_payload = {
        "question": normalized_question,
        "material_scope": sorted(value.casefold() for value in material_scope),
        "variables": sorted(value.casefold() for value in variables),
        "outcomes": sorted(value.casefold() for value in outcomes),
        "mechanisms": sorted(value.casefold() for value in mechanisms),
        "constraints": sorted(value.casefold() for value in constraints),
        "requested_comparator": (
            requested_comparator.casefold() if requested_comparator else None
        ),
    }
    if parent_objective_id is not None:
        identity_payload.update(
            {
                "parent_objective_id": parent_objective_id,
                "parent_analysis_version": parent_analysis_version,
            }
        )
    identity = json.dumps(
        identity_payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = sha1(identity.encode("utf-8")).hexdigest()[:8]
    return f"obj_{slug[:72].strip('-')}_{digest}"


def _is_question_shaped(value: str) -> bool:
    question = value.strip().lower()
    return bool(
        question.endswith(("?", "？"))
        or any(term in question for term in _QUESTION_SIGNAL_TERMS)
    )


def is_question_shaped_objective(objective: ResearchObjective) -> bool:
    return _is_question_shaped(objective.question)


def normalize_objective_terms(values: Iterable[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = value.strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(text)
    return tuple(normalized)


def _stable_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)
    if isinstance(value, (list, tuple, set)):
        return json.dumps(list(value), ensure_ascii=True, sort_keys=True, default=str)
    return str(value or "")


def _scoped_id(prefix: str, *parts: Any) -> str:
    payload = "|".join(_stable_text(part) for part in parts if part is not None)
    digest = sha1((payload or prefix).encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{digest}"


__all__ = [
    "ObjectiveFactSet",
    "PaperStudyDisposition",
    "PaperStudyDispositionStatus",
    "PaperResearchMap",
    "PaperResearchRelationship",
    "PaperResearchScope",
    "PaperResearchSignal",
    "PaperResearchSourceRef",
    "PaperSourceUnitCoverage",
    "PaperSourceUnitCoverageStatus",
    "PreparedDocumentInput",
    "build_paper_research_relationship",
    "build_paper_research_scope",
    "build_paper_research_scope_id",
    "build_paper_research_signal",
    "ReviewKnowledgeItem",
    "ReviewSynthesisMap",
    "build_research_objective_id",
    "is_question_shaped_objective",
    "normalize_objective_terms",
    "_scoped_id",
]
