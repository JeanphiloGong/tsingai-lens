"""Read-only projections and exports for experiment-backed analysis."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any

from workspace.application import workspace_service
from research.domain.comparison_group import ComparisonGroup
from research.domain.finding import Finding
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from exceptions import ResourceConflictException, ResourceNotFoundException
from infra.persistence.database import AsyncSessionLocal
from research.repositories.paper_experiment_repository import StoredPaperExperimentRevision


@dataclass(frozen=True)
class ExperimentAnalysisBundle:
    """All fixed-version records used by one Objective analysis snapshot."""

    selections: tuple[ObjectiveExperimentSelection, ...]
    groups: tuple[ComparisonGroup, ...]
    findings: tuple[Finding, ...]
    revisions: tuple[StoredPaperExperimentRevision, ...]
    review: dict[str, Any] | None = None


from research.repositories.comparison_group_repository import ComparisonGroupRepo
from research.repositories.experiment_finding_repository import ExperimentFindingRepo
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepo,
)
from collections.abc import Mapping
from research.repositories.objective_repository import (
    LegacyObjectiveAnalysisSnapshot,
    ObjectiveAnalysis,
    ObjectiveRepo,
)
from research.repositories.paper_experiment_repository import PaperExperimentRepo


def _legacy_source_reference(
    record: Mapping[str, Any], fingerprints: dict[str, str],
) -> dict[str, Any] | None:
    document_id = record.get("document_id") or record.get("source_document_id")
    source_ref = record.get("source_ref") or record.get("source_locator")
    quote = record.get("source_excerpt") or record.get("quote")
    fingerprint = fingerprints.get(document_id)
    if (not fingerprint or not source_ref or not quote
            or record.get("source_kind") not in {"table", "text_window", "figure"}
            or record.get("source_fingerprint", fingerprint) != fingerprint):
        return None
    return {
        "document_id": str(document_id),
        "source_fingerprint": fingerprint,
        "source_digest": str(record.get("source_digest") or ""),
        "source_kind": record["source_kind"],
        "source_ref": str(source_ref),
        "quote": str(quote),
    }


def _legacy_finding(record: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not record.get("finding_id") or not record.get("statement"):
        raise ResourceConflictException("Incomplete historical finding.", data={"code": "analysis_snapshot_invalid"})
    return {
        "workspace_id": record.get("workspace_id", record.get("collection_id")),
        "objective_id": record.get("objective_id"),
        "analysis_version": record.get("analysis_version"),
        "finding_id": record["finding_id"],
        "statement": record["statement"],
        "factors": list(record.get("factors") or record.get("variables") or ()),
        "outcome": str(record.get("outcome") or ""),
        "direction": str(record.get("direction") or ""),
        "assertion_strength": str(record.get("assertion_strength") or ""),
        "attribution_scope": str(record.get("attribution_scope") or ""),
        "synthesis_status": str(record.get("synthesis_status") or "historical"),
        "certainty": record.get("certainty"),
        "display_rank": int(record.get("display_rank") or index),
        "mechanisms": list(record.get("mechanisms") or ()),
        "scientific_context": dict(record.get("scientific_context") or {}),
        "limitations": list(record.get("limitations") or ()),
        "selection_ids": [],
        "comparison_group_ids": [],
        "origin": str(record.get("origin") or "legacy_snapshot"),
        "parent_finding_id": record.get("parent_finding_id"),
    }


def _legacy_projection(snapshot: LegacyObjectiveAnalysisSnapshot) -> dict[str, Any]:
    if snapshot.status != "succeeded":
        raise ResourceConflictException(
            "Analysis snapshot is not completed.",
            data={"code": "analysis_snapshot_not_completed", "analysis_version": snapshot.analysis_version},
        )
    payload = snapshot.payload
    fingerprints = {}
    for entry in payload.get("document_inputs") or ():
        if (not isinstance(entry, dict) or not entry.get("document_id")
                or entry["document_id"] in fingerprints):
            raise ResourceConflictException("Invalid historical input.", data={"code": "analysis_snapshot_invalid"})
        fingerprints[entry["document_id"]] = entry.get("preparation_fingerprint")
    evidence = []
    for index, item in enumerate(payload.get("evidence_records") or ()):
        record = dict(item) if isinstance(item, Mapping) else {"value": item}
        reference = _legacy_source_reference(record, fingerprints)
        evidence.append({
            "evidence_id": str(record.get("evidence_id") or f"legacy-evidence-{index + 1}"),
            "document_id": record.get("document_id") or record.get("source_document_id"),
            "evidence_role": record.get("evidence_role"),
            "selection_status": record.get("selection_status"),
            "source_excerpt": record.get("source_excerpt") or record.get("quote") or record.get("excerpt"),
            "source_refs": [reference] if reference else [],
            "record": record,
        })
    return {
        "workspace_id": snapshot.workspace_id,
        "objective_id": snapshot.objective_id,
        "analysis_version": snapshot.analysis_version,
        "projection_version": "legacy-objective-analysis.v1",
        "status": snapshot.status,
        "phase": payload.get("phase") or "historical",
        "scientific_record_source": payload.get("scientific_record_source") or "legacy_snapshot",
        "source": snapshot.source,
        "archive_digest": snapshot.archive_digest,
        "selections": [],
        "comparison_groups": [],
        "experiments": [],
        "findings": [
            _legacy_finding(dict(item) if isinstance(item, Mapping) else {"statement": str(item)}, index)
            for index, item in enumerate(payload.get("findings") or ())
        ],
        "legacy_evidence": evidence,
        "paper_contributions": list(payload.get("paper_contributions") or ()),
        "document_inputs": list(payload.get("document_inputs") or ()),
    }


async def _read_legacy_snapshot(
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
) -> LegacyObjectiveAnalysisSnapshot | None:
    return await ObjectiveRepo.read_legacy_analysis(workspace_id, objective_id, analysis_version)


async def read_analysis_bundle(
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
) -> ExperimentAnalysisBundle:
    if analysis_version < 1:
        raise ValueError("analysis_version must be positive")
    analysis = await _validate_analysis_snapshot(
        workspace_id,
        objective_id,
        analysis_version,
    )
    async with AsyncSessionLocal() as db:
        selections = await ObjectiveExperimentSelectionRepo.list_selections(
            db,
            workspace_id,
            objective_id,
            analysis_version,
        )
        groups = await ComparisonGroupRepo.list_groups(
            db,
            workspace_id,
            objective_id,
            analysis_version,
        )
        findings = await ExperimentFindingRepo.list_findings(
            db,
            workspace_id,
            objective_id,
            analysis_version,
        )

        revisions_by_identity: dict[tuple[str, int], StoredPaperExperimentRevision] = {}
        for selection in selections:
            identity = (selection.experiment_id, selection.experiment_version)
            if identity in revisions_by_identity:
                continue
            stored = await PaperExperimentRepo.read_revision(db, *identity)
            if stored is None:
                raise ValueError(
                    "selection references a missing experiment revision: "
                    f"{identity[0]}/{identity[1]}"
                )
            revisions_by_identity[identity] = stored

        review = None
        if analysis.coverage:
            review = dict(
                projection_version="objective-evidence.v2",
                status=analysis.status,
                phase=analysis.phase,
                disposition=analysis.disposition,
                coverage=list(analysis.coverage),
                gaps=list(analysis.gaps),
                reasons=list(analysis.reasons),
            )
            for row in analysis.coverage:
                for ref in row["experiments"]:
                    identity = (ref["experiment_id"], ref["experiment_version"])
                    stored = revisions_by_identity.get(
                        identity
                    ) or await PaperExperimentRepo.read_revision(db, *identity)
                    if not stored or stored.revision.document_id != row["document_id"]:
                        raise ResourceConflictException(
                            "Inconsistent coverage",
                            data={"code": "research_selection_reference_invalid"},
                        )
                    revisions_by_identity[identity] = stored
        return ExperimentAnalysisBundle(
            review=review,
            selections=selections,
            groups=groups,
            findings=findings,
            revisions=tuple(
                revisions_by_identity[key] for key in sorted(revisions_by_identity)
            ),
        )


async def _validate_analysis_snapshot(
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
) -> ObjectiveAnalysis:
    """Require a completed fixed analysis snapshot before reading its records."""

    analysis = await ObjectiveRepo.read_analysis(
        workspace_id, objective_id, analysis_version
    )
    if analysis is None:
        raise ResourceNotFoundException(
            "Analysis snapshot not found.",
            data={
                "code": "analysis_snapshot_not_found",
                "workspace_id": workspace_id,
                "objective_id": objective_id,
                "analysis_version": analysis_version,
            },
        )
    if analysis.status != "succeeded":
        raise ResourceConflictException(
            "Analysis snapshot is not completed.",
            data={
                "code": "analysis_snapshot_not_completed",
                "analysis_version": analysis_version,
            },
        )
    return analysis


async def export_analysis_json(
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
    *,
    user_id: str,
) -> dict[str, Any]:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    legacy = await _read_legacy_snapshot(
        workspace_id, objective_id, analysis_version
    )
    if legacy is not None:
        return _legacy_projection(legacy)
    bundle = await read_analysis_bundle(
        workspace_id,
        objective_id,
        analysis_version,
    )
    return {
        "workspace_id": workspace_id,
        "objective_id": objective_id,
        "analysis_version": analysis_version,
        "projection_version": "paper-experiment-analysis.v1",
        **(bundle.review or {}),
        **{
            "selections": [
                {
                    "selection_id": item.selection_id,
                    "objective_id": item.objective_id,
                    "analysis_version": item.analysis_version,
                    "experiment_id": item.experiment_id,
                    "experiment_version": item.experiment_version,
                    "outcome": item.outcome,
                    "measurement_keys": list(item.measurement_keys),
                    "comparison_keys": list(item.comparison_keys),
                    "missing_context": list(item.missing_context),
                    "reasons": list(item.reasons),
                    "limitations": list(item.limitations),
                }
                for item in bundle.selections
            ],
            "comparison_groups": [
                {
                    "group_id": item.group_id,
                    "objective_id": item.objective_id,
                    "analysis_version": item.analysis_version,
                    "outcome": item.outcome,
                    "comparison_target": item.comparison_target,
                    "comparison_basis": list(item.comparison_basis),
                    "members": [
                        {
                            "selection_id": item.selection_id,
                            "role": item.role,
                            "comparability": item.comparability,
                            "reason": item.reason,
                        }
                        for item in item.members
                    ],
                    "normalizations": [dict(item) for item in item.normalizations],
                    "status": item.status,
                    "limitations": list(item.limitations),
                }
                for item in bundle.groups
            ],
            "findings": [
                {
                    "workspace_id": item.workspace_id,
                    "objective_id": item.objective_id,
                    "analysis_version": item.analysis_version,
                    "finding_id": item.finding_id,
                    "statement": item.statement,
                    "factors": list(item.factors),
                    "outcome": item.outcome,
                    "direction": item.direction,
                    "assertion_strength": item.assertion_strength,
                    "attribution_scope": item.attribution_scope,
                    "synthesis_status": item.synthesis_status,
                    "certainty": item.certainty,
                    "display_rank": item.display_rank,
                    "mechanisms": [
                        {
                            "source_term": mechanism.source_term,
                            "relation_type": mechanism.relation_type,
                            "target_term": mechanism.target_term,
                            "direction": mechanism.direction,
                            "assertion_strength": mechanism.assertion_strength,
                        }
                        for mechanism in item.mechanisms
                    ],
                    "scientific_context": {
                        "material": [
                            {
                                "name": attribute.name,
                                "value": attribute.value,
                                "unit": attribute.unit,
                                **(
                                    {"context_scope": attribute.context_scope}
                                    if attribute.context_scope != "unknown"
                                    else {}
                                ),
                                **(
                                    {"applies_to_outcomes": list(attribute.applies_to_outcomes)}
                                    if attribute.applies_to_outcomes
                                    else {}
                                ),
                            }
                            for attribute in item.scientific_context.material
                        ],
                        "sample": [
                            {
                                "name": attribute.name,
                                "value": attribute.value,
                                "unit": attribute.unit,
                                **(
                                    {"context_scope": attribute.context_scope}
                                    if attribute.context_scope != "unknown"
                                    else {}
                                ),
                                **(
                                    {"applies_to_outcomes": list(attribute.applies_to_outcomes)}
                                    if attribute.applies_to_outcomes
                                    else {}
                                ),
                            }
                            for attribute in item.scientific_context.sample
                        ],
                        "process": [
                            {
                                "name": attribute.name,
                                "value": attribute.value,
                                "unit": attribute.unit,
                                **(
                                    {"context_scope": attribute.context_scope}
                                    if attribute.context_scope != "unknown"
                                    else {}
                                ),
                                **(
                                    {"applies_to_outcomes": list(attribute.applies_to_outcomes)}
                                    if attribute.applies_to_outcomes
                                    else {}
                                ),
                            }
                            for attribute in item.scientific_context.process
                        ],
                        "test": [
                            {
                                "name": attribute.name,
                                "value": attribute.value,
                                "unit": attribute.unit,
                                **(
                                    {"context_scope": attribute.context_scope}
                                    if attribute.context_scope != "unknown"
                                    else {}
                                ),
                                **(
                                    {"applies_to_outcomes": list(attribute.applies_to_outcomes)}
                                    if attribute.applies_to_outcomes
                                    else {}
                                ),
                            }
                            for attribute in item.scientific_context.test
                        ],
                    },
                    "limitations": list(item.limitations),
                    "selection_ids": list(item.selection_ids),
                    "comparison_group_ids": list(item.comparison_group_ids),
                    "origin": item.origin,
                    "source_analysis_version": item.source_analysis_version,
                    "parent_finding_id": item.parent_finding_id,
                    "created_by_user_id": item.created_by_user_id,
                    "created_by_tool_call_id": item.created_by_tool_call_id,
                    "created_at": (item.created_at.isoformat() if item.created_at else None),
                    **(
                        {"selection_ids": list(item.selection_ids)}
                        if item.selection_ids
                        else {}
                    ),
                    **(
                        {"comparison_group_ids": list(item.comparison_group_ids)}
                        if item.comparison_group_ids
                        else {}
                    ),
                    **({"warnings": list(item.warnings)} if item.warnings else {}),
                }
                for item in bundle.findings
            ],
            "experiments": [
                {
                    "experiment_id": item.revision.experiment_id,
                    "document_id": item.revision.document_id,
                    "experiment_version": item.revision.experiment_version,
                    "source_fingerprint": item.revision.source_fingerprint,
                    "label": item.revision.label,
                    "scope_description": item.revision.scope_description,
                    "design_type": item.revision.design_type,
                    "identity_status": item.revision.identity_status,
                    "binding_status": item.revision.binding_status,
                    "variants": [
                        {
                            "variant_key": item.variant_key,
                            "variant_label": item.variant_label,
                            "subject_attributes": [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {"applies_to_outcomes": list(item.applies_to_outcomes)}
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in item.subject_attributes
                            ],
                            "intervention_attributes": [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {"applies_to_outcomes": list(item.applies_to_outcomes)}
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in item.intervention_attributes
                            ],
                            "state": [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {"applies_to_outcomes": list(item.applies_to_outcomes)}
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in item.state
                            ],
                            "population_scope": (
                                dict(item.population_scope)
                                if item.population_scope is not None
                                else None
                            ),
                            "source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.source_refs
                            ],
                            "binding_source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.binding_source_refs
                            ],
                            "binding_status": item.binding_status,
                            "notes": list(item.notes),
                            "identity_specificity": item.identity_specificity,
                            "missing_dimensions": list(item.missing_dimensions),
                            "identity_evidence": list(item.identity_evidence),
                        }
                        for item in item.revision.variants
                    ],
                    "test_conditions": [
                        {
                            "test_key": item.test_key,
                            "test_type": item.test_type,
                            "parameters": [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {"applies_to_outcomes": list(item.applies_to_outcomes)}
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in item.parameters
                            ],
                            "population_scope": (
                                dict(item.population_scope)
                                if item.population_scope is not None
                                else None
                            ),
                            "source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.source_refs
                            ],
                            "binding_status": item.binding_status,
                            "notes": list(item.notes),
                            "protocol_specificity": item.protocol_specificity,
                            "test_identity_status": item.test_identity_status,
                            "protocol_completeness": item.protocol_completeness,
                            "missing_parameters": list(item.missing_parameters),
                            "method": item.method,
                            "standard": item.standard,
                            "outcome_scope": list(item.outcome_scope),
                            "binding_source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.binding_source_refs
                            ],
                            "protocol_evidence": list(item.protocol_evidence),
                        }
                        for item in item.revision.test_conditions
                    ],
                    "measurements": [
                        {
                            "measurement_key": item.measurement_key,
                            "outcome": item.outcome,
                            "variant_key": item.variant_key,
                            "test_key": item.test_key,
                            "value": item.value,
                            "unit": item.unit,
                            "result_text": item.result_text,
                            "statistics": dict(item.statistics),
                            "measurement_scope": dict(item.measurement_scope),
                            "result_kind": item.result_kind,
                            "source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.source_refs
                            ],
                            "binding_source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.binding_source_refs
                            ],
                            "binding_status": item.binding_status,
                            "notes": list(item.notes),
                        }
                        for item in item.revision.measurements
                    ],
                    "comparisons": [
                        {
                            "comparison_key": item.comparison_key,
                            "baseline_variant_key": item.baseline_variant_key,
                            "target_variant_key": item.target_variant_key,
                            "outcome": item.outcome,
                            "baseline_measurement_keys": list(item.baseline_measurement_keys),
                            "target_measurement_keys": list(item.target_measurement_keys),
                            "changed_variables": [
                                {
                                    "name": item.name,
                                    "baseline_value": item.baseline_value,
                                    "target_value": item.target_value,
                                    "unit": item.unit,
                                }
                                for item in item.changed_variables
                            ],
                            "matched_conditions": [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {"applies_to_outcomes": list(item.applies_to_outcomes)}
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in item.matched_conditions
                            ],
                            "basis": item.basis,
                            "direction": item.direction,
                            "reported_statement": item.reported_statement,
                            "attribution_scope": item.attribution_scope,
                            "status": item.status,
                            "reasons": list(item.reasons),
                            "source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.source_refs
                            ],
                            "binding_source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.binding_source_refs
                            ],
                            "relation_status": item.relation_status,
                        }
                        for item in item.revision.comparisons
                    ],
                    "reported_interpretations": [
                        {
                            "statement": item.statement,
                            "kind": item.kind,
                            "measurement_keys": list(item.measurement_keys),
                            "comparison_keys": list(item.comparison_keys),
                            "source_refs": [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in item.source_refs
                            ],
                        }
                        for item in item.revision.reported_interpretations
                    ],
                    "source_refs": [
                        {
                            "document_id": item.document_id,
                            "source_fingerprint": item.source_fingerprint,
                            "source_kind": item.source_kind,
                            "source_ref": item.source_ref,
                            "quote": item.quote,
                        }
                        for item in item.revision.source_refs
                    ],
                    "unresolved_issues": [
                        dict(item) for item in item.revision.unresolved_issues
                    ],
                }
                for item in bundle.revisions
            ],
        },
    }


async def export_analysis_csv(
    workspace_id: str,
    objective_id: str,
    analysis_version: int,
    *,
    user_id: str,
) -> str:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    legacy = await _read_legacy_snapshot(
        workspace_id, objective_id, analysis_version
    )
    if legacy is not None:
        projection = _legacy_projection(legacy)
        output = io.StringIO()
        fields = (
            "workspace_id",
            "objective_id",
            "analysis_version",
            "record_type",
            "finding_id",
            "evidence_id",
            "document_id",
            "source_ref",
            "quote",
            "statement",
            "record",
        )
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for finding, original in zip(projection["findings"], legacy.payload.get("findings") or (), strict=True):
            writer.writerow({
                "workspace_id": workspace_id,
                "objective_id": objective_id,
                "analysis_version": analysis_version,
                "record_type": "finding",
                "finding_id": finding["finding_id"],
                "statement": finding["statement"],
                "record": json.dumps(original, ensure_ascii=False, sort_keys=True),
            })
        for evidence in projection["legacy_evidence"]:
            reference = (evidence.get("source_refs") or [None])[0]
            writer.writerow({
                "workspace_id": workspace_id,
                "objective_id": objective_id,
                "analysis_version": analysis_version,
                "record_type": "evidence",
                "evidence_id": evidence["evidence_id"],
                "document_id": evidence.get("document_id") or "",
                "source_ref": reference.get("source_ref") if reference else "",
                "quote": reference.get("quote") if reference else evidence.get("source_excerpt") or "",
                "record": json.dumps(evidence["record"], ensure_ascii=False, sort_keys=True),
            })
        return output.getvalue()
    bundle = await read_analysis_bundle(
        workspace_id,
        objective_id,
        analysis_version,
    )
    revision_by_identity = {
        (
            item.revision.experiment_id,
            item.revision.experiment_version,
        ): item.revision
        for item in bundle.revisions
    }
    variants_by_identity = {
        (
            revision.experiment_id,
            revision.experiment_version,
            variant.variant_key,
        ): variant
        for revision in (item.revision for item in bundle.revisions)
        for variant in revision.variants
    }
    tests_by_identity = {
        (revision.experiment_id, revision.experiment_version, test.test_key): test
        for revision in (item.revision for item in bundle.revisions)
        for test in revision.test_conditions
    }
    rows: list[dict[str, str]] = []
    for selection in bundle.selections:
        revision = revision_by_identity.get(
            (selection.experiment_id, selection.experiment_version)
        )
        if revision is None:
            continue
        selected_keys = set(selection.measurement_keys)
        for measurement in revision.measurements:
            if measurement.measurement_key not in selected_keys:
                continue
            variant = variants_by_identity.get(
                (
                    revision.experiment_id,
                    revision.experiment_version,
                    measurement.variant_key,
                )
            )
            test = tests_by_identity.get(
                (
                    revision.experiment_id,
                    revision.experiment_version,
                    measurement.test_key,
                )
            )
            comparison_keys = tuple(
                comparison.comparison_key
                for comparison in revision.comparisons
                if measurement.measurement_key
                in (
                    *comparison.baseline_measurement_keys,
                    *comparison.target_measurement_keys,
                )
            )
            rows.append(
                {
                    "workspace_id": workspace_id,
                    "objective_id": objective_id,
                    "analysis_version": str(analysis_version),
                    "selection_id": selection.selection_id,
                    "experiment_id": revision.experiment_id,
                    "experiment_version": str(revision.experiment_version),
                    "measurement_key": measurement.measurement_key,
                    "variant_key": measurement.variant_key or "",
                    "variant_label": variant.variant_label if variant else "",
                    "variant_subject_attributes": json.dumps(
                        (
                            [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {
                                            "applies_to_outcomes": list(
                                                item.applies_to_outcomes
                                            )
                                        }
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in variant.subject_attributes
                            ]
                            if variant
                            else []
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "variant_intervention_attributes": json.dumps(
                        (
                            [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {
                                            "applies_to_outcomes": list(
                                                item.applies_to_outcomes
                                            )
                                        }
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in variant.intervention_attributes
                            ]
                            if variant
                            else []
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "variant_state": json.dumps(
                        (
                            [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {
                                            "applies_to_outcomes": list(
                                                item.applies_to_outcomes
                                            )
                                        }
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in variant.state
                            ]
                            if variant
                            else []
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "variant_population_scope": json.dumps(
                        (
                            dict(variant.population_scope)
                            if variant and variant.population_scope is not None
                            else {}
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "variant_binding_status": (
                        variant.binding_status if variant else ""
                    ),
                    "variant_source_refs": json.dumps(
                        (
                            [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in variant.source_refs
                            ]
                            if variant
                            else []
                        ),
                        ensure_ascii=False,
                    ),
                    "variant_binding_source_refs": json.dumps(
                        (
                            [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in variant.binding_source_refs
                            ]
                            if variant
                            else []
                        ),
                        ensure_ascii=False,
                    ),
                    "test_key": measurement.test_key or "",
                    "test_type": test.test_type if test else "",
                    "test_parameters": json.dumps(
                        (
                            [
                                {
                                    "name": item.name,
                                    "value": item.value,
                                    "unit": item.unit,
                                    **(
                                        {"context_scope": item.context_scope}
                                        if item.context_scope != "unknown"
                                        else {}
                                    ),
                                    **(
                                        {
                                            "applies_to_outcomes": list(
                                                item.applies_to_outcomes
                                            )
                                        }
                                        if item.applies_to_outcomes
                                        else {}
                                    ),
                                }
                                for item in test.parameters
                            ]
                            if test
                            else []
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "test_population_scope": json.dumps(
                        (
                            dict(test.population_scope)
                            if test and test.population_scope is not None
                            else {}
                        ),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "test_method": test.method if test and test.method else "",
                    "test_standard": (test.standard if test and test.standard else ""),
                    "test_outcome_scope": json.dumps(
                        list(test.outcome_scope) if test else [],
                        ensure_ascii=False,
                    ),
                    "test_protocol_specificity": (
                        test.protocol_specificity if test else ""
                    ),
                    "test_identity_status": (test.test_identity_status if test else ""),
                    "test_protocol_completeness": (
                        test.protocol_completeness if test else ""
                    ),
                    "test_missing_parameters": json.dumps(
                        list(test.missing_parameters) if test else [],
                        ensure_ascii=False,
                    ),
                    "test_binding_status": test.binding_status if test else "",
                    "test_source_refs": json.dumps(
                        (
                            [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in test.source_refs
                            ]
                            if test
                            else []
                        ),
                        ensure_ascii=False,
                    ),
                    "test_binding_source_refs": json.dumps(
                        (
                            [
                                {
                                    "document_id": item.document_id,
                                    "source_fingerprint": item.source_fingerprint,
                                    "source_kind": item.source_kind,
                                    "source_ref": item.source_ref,
                                    "quote": item.quote,
                                }
                                for item in test.binding_source_refs
                            ]
                            if test
                            else []
                        ),
                        ensure_ascii=False,
                    ),
                    "test_protocol_evidence": json.dumps(
                        list(test.protocol_evidence) if test else [],
                        ensure_ascii=False,
                    ),
                    "outcome": measurement.outcome,
                    "value": (
                        "" if measurement.value is None else str(measurement.value)
                    ),
                    "unit": measurement.unit or "",
                    "result_text": measurement.result_text or "",
                    "statistics": json.dumps(
                        dict(measurement.statistics),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "measurement_scope": json.dumps(
                        dict(measurement.measurement_scope),
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    "source_refs": json.dumps(
                        [
                            {
                                "document_id": item.document_id,
                                "source_fingerprint": item.source_fingerprint,
                                "source_kind": item.source_kind,
                                "source_ref": item.source_ref,
                                "quote": item.quote,
                            }
                            for item in measurement.source_refs
                        ],
                        ensure_ascii=False,
                    ),
                    "binding_source_refs": json.dumps(
                        [
                            {
                                "document_id": item.document_id,
                                "source_fingerprint": item.source_fingerprint,
                                "source_kind": item.source_kind,
                                "source_ref": item.source_ref,
                                "quote": item.quote,
                            }
                            for item in measurement.binding_source_refs
                        ],
                        ensure_ascii=False,
                    ),
                    "binding_status": measurement.binding_status,
                    "result_kind": measurement.result_kind,
                    "notes": json.dumps(list(measurement.notes), ensure_ascii=False),
                    "comparison_keys": json.dumps(
                        list(comparison_keys), ensure_ascii=False
                    ),
                    "selection_comparison_keys": json.dumps(
                        list(selection.comparison_keys), ensure_ascii=False
                    ),
                }
            )

    output = io.StringIO(newline="")
    fieldnames = (
        "workspace_id",
        "objective_id",
        "analysis_version",
        "selection_id",
        "experiment_id",
        "experiment_version",
        "measurement_key",
        "variant_key",
        "variant_label",
        "variant_subject_attributes",
        "variant_intervention_attributes",
        "variant_state",
        "variant_population_scope",
        "variant_binding_status",
        "variant_source_refs",
        "variant_binding_source_refs",
        "test_key",
        "test_type",
        "test_parameters",
        "test_population_scope",
        "test_method",
        "test_standard",
        "test_outcome_scope",
        "test_protocol_specificity",
        "test_identity_status",
        "test_protocol_completeness",
        "test_missing_parameters",
        "test_binding_status",
        "test_source_refs",
        "test_binding_source_refs",
        "test_protocol_evidence",
        "outcome",
        "value",
        "unit",
        "result_text",
        "statistics",
        "measurement_scope",
        "source_refs",
        "binding_source_refs",
        "binding_status",
        "result_kind",
        "notes",
        "comparison_keys",
        "selection_comparison_keys",
    )
    if bundle.review:
        review = bundle.review
        fieldnames += ("phase", "disposition", "reasons", "record_type", "record_json")
        common = dict(
            phase=review["phase"],
            disposition=review["disposition"],
            reasons=json.dumps(review["reasons"], ensure_ascii=False),
        )
        for row in rows:
            row.update(common, record_type="measurement")
        for kind, records in [("coverage", review["coverage"]), ("gap", review["gaps"])]:
            for record in records:
                rows.append(
                    dict(
                        common,
                        workspace_id=workspace_id,
                        objective_id=objective_id,
                        analysis_version=str(analysis_version),
                        record_type=kind,
                        record_json=json.dumps(record, ensure_ascii=False),
                    )
                )
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


__all__ = [
    "ExperimentAnalysisBundle",
    "read_analysis_bundle",
    "export_analysis_json",
    "export_analysis_csv",
]
