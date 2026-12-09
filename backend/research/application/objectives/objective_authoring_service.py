"""Application operations for durable Research Objective records."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from workspace.application import workspace_service
from research.discovery.domain.objective import is_question_shaped_objective
from research.discovery.domain.objective import build_research_objective_id
from exceptions import (
    RequestInvalidException,
    ResourceConflictException,
    ResourceNotFoundException,
)
from research.repositories.objective_repository import ObjectiveRepo
from research.application.results import experiment_query_service
from research.domain.objective import ResearchObjective


async def create_chat_assisted_candidate(
    *,
    workspace_id: str,
    user_id: str,
    tool_call_id: str,
    question: str,
    material_scope: list[str],
    variables: list[str],
    outcomes: list[str],
    mechanisms: list[str],
    constraints: list[str],
    requested_comparator: str | None,
    seed_document_ids: list[str],
    excluded_document_ids: list[str],
    parent_objective_id: str | None = None,
    parent_analysis_version: int | None = None,
    derivation_basis: list[dict[str, Any]] | None = None,
) -> ResearchObjective:
    """Persist one explicitly authored, still-untested research question."""

    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    if len(outcomes) != 1:
        raise RequestInvalidException(
            "chat-assisted objective requires exactly one outcome"
        )
    if parent_objective_id is not None:
        if parent_analysis_version is None or not derivation_basis:
            raise RequestInvalidException(
                "derived Objective requires a parent analysis version and basis"
            )
        parent = await ObjectiveRepo.read_objective(workspace_id, parent_objective_id)
        if parent is None:
            raise ResourceNotFoundException(
                data={"code": "objective_not_found", "objective_id": parent_objective_id}
            )
        if parent.published_analysis_version != parent_analysis_version:
            raise ResourceConflictException(
                "parent Objective analysis version is no longer published",
                data={
                    "code": "objective_parent_analysis_stale",
                    "objective_id": parent_objective_id,
                },
            )
        derivation_basis = await _canonicalize_derived_objective_basis(
            workspace_id=workspace_id,
            parent_objective_id=parent_objective_id,
            parent_analysis_version=parent_analysis_version,
            derivation_basis=derivation_basis,
        )

    objective = ResearchObjective(
        workspace_id=workspace_id,
        objective_id=build_research_objective_id(
            question=question,
            material_scope=tuple(material_scope),
            variables=tuple(variables),
            outcomes=tuple(outcomes),
            mechanisms=tuple(mechanisms),
            constraints=tuple(constraints),
            requested_comparator=requested_comparator,
            parent_objective_id=parent_objective_id,
            parent_analysis_version=parent_analysis_version,
        ),
        question=question,
        material_scope=tuple(material_scope),
        variables=tuple(variables),
        outcomes=tuple(outcomes),
        mechanisms=tuple(mechanisms),
        constraints=tuple(constraints),
        requested_comparator=requested_comparator,
        seed_document_ids=tuple(seed_document_ids),
        excluded_document_ids=tuple(excluded_document_ids),
        confidence=0,
        reason=None,
        origin="chat_assisted",
        created_by_user_id=user_id,
        created_by_tool_call_id=tool_call_id,
        parent_objective_id=parent_objective_id,
        parent_analysis_version=parent_analysis_version,
        derivation_basis=tuple(derivation_basis or ()),
    )
    if not is_question_shaped_objective(objective):
        raise RequestInvalidException("chat-assisted objective question is not question-shaped")

    for document_id in dict.fromkeys(
        (*objective.seed_document_ids, *objective.excluded_document_ids)
    ):
        await workspace_service.get_document(workspace_id, document_id)
    objective = replace(
        objective,
        reason=(
            "User-authored research question. Its paper links describe question provenance; "
            "analysis has not yet established a result."
        ),
    )
    return await ObjectiveRepo.create_authored_candidate(
        objective,
        created_by_user_id=user_id,
        created_by_tool_call_id=tool_call_id,
    )


async def confirm_objective(
    *,
    workspace_id: str,
    user_id: str,
    objective_id: str,
) -> ResearchObjective:
    """Record an explicit Objective confirmation for callers that still expose it."""

    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    return await ObjectiveRepo.confirm_objective(workspace_id, objective_id)


async def _canonicalize_derived_objective_basis(
    *,
    workspace_id: str,
    parent_objective_id: str,
    parent_analysis_version: int,
    derivation_basis: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate derivation against the experiment graph published by the parent."""

    bundle = await experiment_query_service.read_analysis_bundle(
        workspace_id,
        parent_objective_id,
        parent_analysis_version,
    )
    findings = {item.finding_id: item for item in bundle.findings}
    selections = {item.selection_id: item for item in bundle.selections}
    groups = {item.group_id: item for item in bundle.groups}
    canonical: list[dict[str, Any]] = []
    for item in derivation_basis:
        if not isinstance(item, Mapping):
            raise RequestInvalidException("objective derivation basis entries must be mappings")
        kind = str(item.get("kind") or "").strip()
        reference_id = str(item.get("reference_id") or "").strip()
        rationale = str(item.get("rationale") or "").strip()
        if not kind or not reference_id or not rationale:
            raise RequestInvalidException(
                "objective derivation basis requires kind, reference_id and rationale"
            )
        if kind == "finding":
            record = findings.get(reference_id)
            snapshot = {"statement": record.statement[:1000]} if record else None
        elif kind == "selection":
            record = selections.get(reference_id)
            snapshot = {"outcome": record.outcome} if record else None
        elif kind == "comparison_group":
            record = groups.get(reference_id)
            snapshot = (
                {"outcome": record.outcome, "status": record.status}
                if record
                else None
            )
        else:
            raise RequestInvalidException(
                f"unsupported objective derivation basis kind: {kind}"
            )
        if snapshot is None:
            raise RequestInvalidException(
                f"{kind} is not part of the published parent analysis"
            )
        canonical.append(
            {
                "kind": kind,
                "reference_id": reference_id,
                "rationale": rationale,
                "status": "validated",
                "snapshot": snapshot,
            }
        )
    return canonical


__all__ = ["create_chat_assisted_candidate", "confirm_objective"]
