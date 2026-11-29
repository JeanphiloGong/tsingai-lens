from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from application.core.objectives.discovery.question_formation import (
    QUESTION_FORMATION_PROMPT_VERSION,
    QUESTION_FORMATION_SYSTEM_PROMPT,
    CandidateQuestionsModelOutput,
)
from application.core.objectives.llm.structured_response import StructuredResponseClient
from research.discovery.application.paper_map_sources import _build_source_items, _select_paper_map_items
from research.discovery.domain.paper_map import PaperResearchMap
from research.domain.objective import ResearchObjective
from domain.core.research_objective import (
    build_research_objective_id,
    normalize_objective_terms,
)


@dataclass(frozen=True)
class CandidatePaperSelection:
    """Reading provenance, not validated Evidence or experimental comparability."""

    paper_map: PaperResearchMap
    source_texts: tuple[tuple[str, str], ...]
    role: Literal["inspect", "background"]
    reason: str
    relationship_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CandidateQuestion:
    objective: ResearchObjective
    papers: tuple[CandidatePaperSelection, ...]


@dataclass(frozen=True)
class CandidateQuestionBatch:
    candidates: tuple[CandidateQuestion, ...]
    abstention_reason: str | None


def candidate_excerpts(
    paper_maps: tuple[PaperResearchMap, ...],
    source_inputs: Mapping[str, Any],
    *,
    max_items_per_document: int = 8,
    max_chars_per_item: int = 1200,
) -> dict[tuple[str, str], str]:
    documents = {document.document_id: document for document in source_inputs["documents"]}
    excerpts: dict[tuple[str, str], str] = {}
    for paper_map in paper_maps:
        document = documents[paper_map.document_id]
        items = _build_source_items(
            document=document,
            blocks=list(document.blocks),
            tables=list(document.tables),
            table_rows=list(document.table_rows),
            figures=list(document.figures),
            document_tree=source_inputs["document_trees_by_document_id"].get(
                document.document_id
            ),
        )
        cited_refs = {
            (reference.source_kind, reference.source_ref)
            for study in paper_map.studies
            for relationship in study.relationships
            for reference in relationship.source_refs
        }
        preferred = [
            item
            for item in items
            if (item.source_kind, item.source_ref) in cited_refs
        ]
        selected: dict[str, str] = {}
        for item in (*preferred, *_select_paper_map_items(items)):
            if item.source_ref in selected:
                continue
            content = (
                item.content
                if isinstance(item.content, str)
                else json.dumps(item.content, ensure_ascii=False)
            )
            if content.strip():
                selected[item.source_ref] = content[:max_chars_per_item]
            if len(selected) >= max_items_per_document:
                break
        excerpts.update(
            {
                (document.document_id, source_ref): content
                for source_ref, content in selected.items()
            }
        )
    return excerpts


def propose_candidate_questions(
    workspace_id: str,
    *,
    paper_maps: tuple[PaperResearchMap, ...],
    source_texts: Mapping[tuple[str, str], str],
    response_client: StructuredResponseClient,
    research_interest: str | None = None,
    max_prompt_tokens: int = 32000,
    max_completion_tokens: int = 8192,
    request_timeout_s: float = 180,
) -> CandidateQuestionBatch:
    """Form reading questions for Discovery from prepared papers.

    The caller supplies authorized, prepared papers and original excerpts.
    Retained reading selections are not a frozen analysis scope.
    """
    if not workspace_id.strip():
        raise ValueError("candidate question formation requires workspace_id")
    if min(max_prompt_tokens, max_completion_tokens, request_timeout_s) <= 0:
        raise ValueError("candidate question request budget must be positive")
    maps = {paper.document_id: paper for paper in paper_maps}
    if len(maps) != len(paper_maps):
        raise ValueError("candidate question papers must have unique document ids")
    if len(maps) > 12:
        raise ValueError("candidate question formation supports at most 12 papers")
    for (document_id, source_ref), text in source_texts.items():
        if document_id not in maps or not source_ref.strip() or not text.strip():
            raise ValueError("candidate question excerpt has invalid ownership or text")
    if not maps:
        return CandidateQuestionBatch((), "No prepared papers were supplied.")
    papers = []
    for document_id, paper_map in maps.items():
        excerpts = [
            {"source_ref": ref, "text": text}
            for (owner, ref), text in source_texts.items()
            if owner == document_id
        ]
        if not excerpts:
            raise ValueError("candidate question paper requires original excerpts")
        papers.append(
            {
                "document_id": document_id,
                "paper_map": {
                    "document_id": paper_map.document_id,
                    "doc_role": paper_map.doc_role,
                    "studies": [
                        {
                            "study_id": study.study_id,
                            "document_id": study.document_id,
                            "design_type": study.design_type,
                            "claim_scope": study.claim_scope,
                            "experiment_label": study.experiment_label,
                            "material_scope": list(study.material_scope),
                            "process_context": list(study.process_context),
                            "relationships": [
                                {
                                    "relationship_id": item.relationship_id,
                                    "varied_factors": list(item.varied_factors),
                                    "outcome": item.outcome,
                                    "source_refs": [
                                        {
                                            "source_kind": item.source_kind,
                                            "source_ref": item.source_ref,
                                        }
                                        for item in item.source_refs
                                    ],
                                    "confidence": item.confidence,
                                }
                                for item in study.relationships
                            ],
                            "confidence": study.confidence,
                        }
                        for study in paper_map.studies
                    ],
                    "evidence_density": paper_map.evidence_density,
                    "confidence": paper_map.confidence,
                    "warnings": list(paper_map.warnings),
                    "unresolved_signals": [
                        {
                            "signal_id": signal.signal_id,
                            "signal_type": signal.signal_type,
                            "label": signal.label,
                            "variable_role": signal.variable_role,
                            "design_type": signal.design_type,
                            "claim_scope": signal.claim_scope,
                            "experiment_label": signal.experiment_label,
                            "material_scope": list(signal.material_scope),
                            "process_context": list(signal.process_context),
                            "source_refs": [
                                {
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                }
                                for item in signal.source_refs
                            ],
                            "confidence": signal.confidence,
                            "reason": signal.reason,
                        }
                        for signal in paper_map.unresolved_signals
                    ],
                    "source_unit_coverage": [
                        {
                            "source_unit_id": item.source_unit_id,
                            "window_id": item.window_id,
                            "source_kind": item.source_kind,
                            "source_ref": item.source_ref,
                            "status": item.status.value,
                            "reason": item.reason,
                        }
                        for item in paper_map.source_unit_coverage
                    ],
                    "map_status": paper_map.map_status,
                    "map_limitations": list(paper_map.map_limitations),
                    "review_synthesis": {
                        field_name: [
                            {
                                "content": item.content,
                                "material_scope": list(item.material_scope),
                                "variables": list(item.variables),
                                "outcomes": list(item.outcomes),
                                "conditions": list(item.conditions),
                                "source_refs": [
                                    {
                                        "source_kind": item.source_kind,
                                        "source_ref": item.source_ref,
                                    }
                                    for item in item.source_refs
                                ],
                                "confidence": item.confidence,
                            }
                            for item in getattr(paper_map.review_synthesis, field_name)
                        ]
                        for field_name in (
                            "synthesis_claims",
                            "disputes",
                            "evidence_gaps",
                            "citation_leads",
                        )
                    },
                    "input_fingerprint": paper_map.input_fingerprint,
                    "map_version": paper_map.map_version,
                    "generated_at": paper_map.generated_at,
                },
                "excerpts": excerpts,
            }
        )
    user_prompt = json.dumps(
        {"research_interest": research_interest, "papers": papers},
        ensure_ascii=False,
    )
    prompt_tokens = response_client.estimate_prompt_tokens(
        system_prompt=QUESTION_FORMATION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=CandidateQuestionsModelOutput,
    )
    if prompt_tokens > max_prompt_tokens:
        raise ValueError(
            "candidate question input exceeds prompt budget; select a smaller reading set"
        )

    parsed = response_client.complete(
        system_prompt=QUESTION_FORMATION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=CandidateQuestionsModelOutput,
        max_completion_tokens=max_completion_tokens,
        force_json_text=True,
        json_completion=partial(
            response_client.complete_json,
            max_attempts=1,
            fail_on_output_saturation=True,
            postprocess_response=lambda result: _validate_question_selections(
                result,
                source_texts=source_texts,
                paper_maps=maps,
            ),
        ),
        before_request=lambda: request_timeout_s,
        task_type="objective_question_formation",
        prompt_version=QUESTION_FORMATION_PROMPT_VERSION,
    )
    _validate_question_selections(parsed, source_texts=source_texts, paper_maps=maps)
    candidates = []
    for rank, proposal in enumerate(parsed.proposals, start=1):
        selections = tuple(
            CandidatePaperSelection(
                paper_map=maps[paper.document_id],
                source_texts=tuple(
                    (ref, source_texts[paper.document_id, ref])
                    for ref in paper.source_refs
                ),
                role=paper.role,
                reason=paper.reason,
                relationship_ids=tuple(paper.relationship_ids),
            )
            for paper in proposal.papers
        )
        reading_sources = []
        linked_relationship_ids: list[str] = []
        for paper in selections:
            mapped_relationships = {
                relationship.relationship_id: relationship
                for study in paper.paper_map.studies
                for relationship in study.relationships
            }
            if paper.role == "background" and paper.relationship_ids:
                raise ValueError("background paper cannot supply objective relationships")
            for relationship_id in paper.relationship_ids:
                relationship = mapped_relationships.get(relationship_id)
                if relationship is None:
                    raise ValueError("relationship belongs to another paper")
                cited_refs = {ref for ref, _ in paper.source_texts}
                if not any(reference.source_ref in cited_refs for reference in relationship.source_refs):
                    raise ValueError("relationship is not supported by the cited Source")
                linked_relationship_ids.append(relationship_id)
            reading_sources.append({
                "document_id": paper.paper_map.document_id,
                "role": paper.role,
                "source_refs": [ref for ref, _ in paper.source_texts],
                "relationship_ids": list(paper.relationship_ids),
                "reason": paper.reason,
                "map_limitations": list(paper.paper_map.map_limitations),
                "map_input_fingerprint": paper.paper_map.input_fingerprint,
            })
        question = proposal.question.strip()
        material_scope = normalize_objective_terms(proposal.material_scope)
        variables = normalize_objective_terms(proposal.variables)
        outcomes = (proposal.outcome.strip(),)
        constraints = normalize_objective_terms(proposal.constraints)
        objective = ResearchObjective(
            workspace_id=workspace_id,
            objective_id=build_research_objective_id(
                question=question,
                material_scope=material_scope,
                variables=variables,
                outcomes=outcomes,
                mechanisms=(),
                constraints=constraints,
                requested_comparator=None,
            ),
            question=question,
            material_scope=material_scope,
            variables=variables,
            outcomes=outcomes,
            mechanisms=(),
            constraints=constraints,
            requested_comparator=None,
            seed_document_ids=tuple(
                paper.paper_map.document_id
                for paper in selections
                if paper.role == "inspect"
            ),
            excluded_document_ids=(),
            confidence=0,
            reason=proposal.reason,
            source_relationship_ids=tuple(dict.fromkeys(linked_relationship_ids)),
            reading_sources=tuple(reading_sources),
            rank=rank,
        )
        candidates.append(CandidateQuestion(objective, selections))
    return CandidateQuestionBatch(tuple(candidates), parsed.abstention_reason)


def _validate_question_selections(
    result: CandidateQuestionsModelOutput,
    *,
    source_texts: Mapping[tuple[str, str], str],
    paper_maps: Mapping[str, PaperResearchMap] | None = None,
) -> CandidateQuestionsModelOutput:
    if not result.proposals:
        if not (result.abstention_reason or "").strip():
            raise ValueError("empty question proposal requires an abstention reason")
    elif result.abstention_reason is not None:
        raise ValueError("question proposals cannot also claim abstention")
    for proposal in result.proposals:
        seen = set()
        if not any(p.role == "inspect" for p in proposal.papers):
            raise ValueError("a candidate question needs at least one inspection paper")
        for paper in proposal.papers:
            if paper.document_id in seen:
                raise ValueError("duplicate paper selection in candidate question")
            seen.add(paper.document_id)
            if len(set(paper.source_refs)) != len(paper.source_refs):
                raise ValueError("duplicate Source reference in paper selection")
            if paper_maps is not None and paper.document_id not in paper_maps:
                raise ValueError("candidate paper is not in the supplied Paper Maps")
            if any(
                (paper.document_id, ref) not in source_texts
                for ref in paper.source_refs
            ):
                raise ValueError(
                    "candidate question references an unavailable paper Source"
                )
    return result
