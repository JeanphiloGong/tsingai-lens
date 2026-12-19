"""Verify the reconstruction before accepting an Objective review."""

from dataclasses import asdict

from exceptions import RequestInvalidException, ResourceConflictException
from research.application.paper_experiment_service import (
    _draft_batches,
    checked_sources,
    screening_record,
    scope_for,
)
from research.repositories.work_item_repository import WorkItemRepository

CONTRACT = "research-work-item.v2"


def invalid(code="research_coverage_invalid"):
    raise RequestInvalidException(data={"code": code})


def conflict():
    raise ResourceConflictException(
        "Review changed", data={"code": "research_revision_conflict"}
    )


async def review_inputs(db, item, payload, selection_revision):
    docs, snapshot = scope_for(item, payload)
    repo = WorkItemRepository()
    row = await repo.reconstruction(db, item.work_item_id, revision=selection_revision)
    if not row or row.status != "completed":
        invalid()
    state = row.checkpoint.get("research_state") or {}
    if state.get("document_ids") != docs or state.get("objective_snapshot") != snapshot:
        conflict()
    if "proposal_version" in state and state["proposal_version"] != CONTRACT:
        conflict()
    batches = _draft_batches(row.checkpoint)
    if (
        len(batches) != len(docs)
        or any(b.get("document_id") not in docs for b in batches)
        or {b["document_id"] for b in batches} != set(docs)
    ):
        invalid()
    screens = await repo.reconstruction_outputs(db, item.work_item_id, "screening_task")
    reviewed = {}
    for batch in sorted(batches, key=lambda b: b["document_id"]):
        doc = batch["document_id"]
        try:
            if "proposal_version" not in state and "read_digests" not in batch:
                from research.application.results.legacy_review import recover_reads

                batch = recover_reads(batch, row.checkpoint)
            refs = await checked_sources(db, item.workspace_id, batch)
            screen = screening_record(batch, refs) if not batch.get("experiments") else None
            reviewed[doc] = dict(
                document_id=doc,
                screening=screen,
                source_version=batch["source_version"],
                preparation_fingerprint=batch["source_fingerprint"],
                sources={
                    k: dict(v, source_digest=batch["read_digests"][k]) for k, v in refs.items()
                },
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RequestInvalidException(
                data={"code": "research_selection_reference_invalid"}
            ) from exc
    expected = [row.task_id] if any(r["screening"] for r in reviewed.values()) else []
    if screens != expected:
        invalid()
    return snapshot, reviewed


def check_links(reviewed, revisions):
    docs = {r.document_id for r in revisions.values()}
    if docs != {d for d, r in reviewed.items() if not r["screening"]}:
        invalid()
    for rev in revisions.values():
        record = reviewed[rev.document_id]
        if rev.source_fingerprint != record["preparation_fingerprint"]:
            conflict()
        if not rev.source_refs:
            invalid("research_selection_reference_invalid")
        for obj in (
            rev,
            *rev.measurements,
            *rev.comparisons,
            *rev.variants,
            *rev.test_conditions,
            *rev.reported_interpretations,
        ):
            for ref in (*obj.source_refs, *getattr(obj, "binding_source_refs", ())):
                if not any(
                    asdict(ref).items() <= src.items() for src in record["sources"].values()
                ):
                    invalid("research_selection_reference_invalid")


def facts(entry, revisions):
    rev = revisions.get(entry.experiment_key)
    if not rev:
        invalid("research_selection_experiment_unknown")
    ms = {m.measurement_key: m for m in rev.measurements}
    cs = {c.comparison_key: c for c in rev.comparisons}
    try:
        measures = [ms[key] for key in entry.measurement_keys]
        comparisons = [cs[key] for key in entry.comparison_keys]
    except KeyError as exc:
        raise RequestInvalidException(
            data={"code": "research_selection_reference_invalid"}
        ) from exc
    if any(x.outcome != entry.outcome for x in measures + comparisons):
        invalid("research_selection_outcome_mismatch")
    if any(
        not set(c.baseline_measurement_keys + c.target_measurement_keys)
        <= set(entry.measurement_keys)
        for c in comparisons
    ):
        invalid("research_selection_reference_invalid")
    variants = {v.variant_key for v in rev.variants}
    tests = {t.test_key for t in rev.test_conditions}
    if any(
        (m.variant_key is not None and m.variant_key not in variants)
        or (m.test_key is not None and m.test_key not in tests)
        for m in measures
    ):
        invalid("research_selection_reference_invalid")
    return rev, measures, comparisons


def resolve_observation(note, doc, evidence, revisions):
    result = note.model_dump(exclude_none=True)
    if note.source_label:
        ref = evidence["sources"].get(note.source_label)
        if not evidence["screening"] or not ref or note.statement not in ref["quote"]:
            invalid("research_selection_reference_invalid")
        return dict(result, result_kind="reported", source_refs=[ref])
    rev = revisions.get(note.experiment_key)
    if not rev or rev.document_id != doc:
        invalid("research_selection_experiment_unknown")
    m = next((m for m in rev.measurements if m.measurement_key == note.measurement_key), None)
    if not m or not m.source_refs or note.statement != m.result_text:
        invalid("research_selection_reference_invalid")
    refs = {
        (ref["source_kind"], ref["source_ref"]): ref for ref in evidence["sources"].values()
    }
    return dict(
        result,
        result_kind=m.result_kind,
        binding_status=m.binding_status,
        missing_context=[k for k in ("variant_key", "test_key") if not getattr(m, k)],
        source_refs=[refs[ref.source_kind, ref.source_ref] for ref in m.source_refs],
    )


def review(proposal, reviewed, revisions):
    checked = [facts(entry, revisions) for entry in proposal.selections]
    for rev, ms, cs in checked:
        if (
            rev.binding_status not in {"bound", "partial"}
            or any(
                m.binding_status != "direct"
                or not m.variant_key
                or not m.test_key
                or not m.source_refs
                or m.result_kind == "simulated"
                for m in ms
            )
            or any(
                c.status != "ready"
                or c.relation_status not in {"direct", "derived"}
                or not c.source_refs
                for c in cs
            )
        ):
            invalid("research_selection_binding_incomplete")
    selected = {rev.document_id for rev, _, _ in checked}
    rows = {c.document_id: c for c in proposal.coverage}
    if len(rows) != len(proposal.coverage) or rows.keys() != reviewed.keys():
        invalid()
    result = []
    for doc, evidence in reviewed.items():
        c = rows[doc]
        if (doc in selected) != (c.status == "selected"):
            invalid()
        screen = evidence["screening"]
        if screen and (c.status == "excluded") != screen["complete"]:
            invalid()
        if c.status == "excluded" and any(
            issue.get("kind") == "coverage_incomplete"
            for revision in revisions.values()
            if revision.document_id == doc
            for issue in revision.unresolved_issues
        ):
            invalid()
        result.append(
            dict(
                document_id=doc,
                status=c.status,
                reason=c.reason,
                screening_note=screen["note"] if screen else None,
                source_refs=list(evidence["sources"].values()),
                experiments=[
                    dict(experiment_id=r.experiment_id, experiment_version=r.experiment_version)
                    for r in revisions.values()
                    if r.document_id == doc
                ],
                observations=[
                    resolve_observation(n, doc, evidence, revisions) for n in c.observations
                ],
            )
        )
    return result


async def verify_review(db, item, objective, data, selection_ids):
    """Validate the frozen selection and return the Objective scope for synthesis."""
    repo = WorkItemRepository()
    previous = item.revision - 1
    accepted = await repo.accepted_selection_task(db, item.work_item_id, previous)
    if not accepted:
        invalid("research_finding_selection_unknown")
    # A v1 handoff already committed before the upgrade only linked formal
    # selections. Never infer an exclusion or an empty result from missing data.
    if (
        data.get("analysis_contract_version") == "research-work-item.v1"
        and "coverage" not in data
        and "selection_task_id" not in data
    ):
        if not selection_ids:
            invalid("research_finding_selection_unknown")
        snapshot, inputs = await review_inputs(db, item, objective, previous)
        expected = {doc: record["preparation_fingerprint"] for doc, record in inputs.items()}
        frozen = data.get("document_inputs") or []
        if (
            len(frozen) != len(expected)
            or any(
                expected.get(row["document_id"]) != row["preparation_fingerprint"]
                for row in frozen
            )
            or len({row["document_id"] for row in frozen}) != len(expected)
        ):
            conflict()
        return snapshot, accepted
    if (
        data.get("analysis_contract_version") not in {CONTRACT, "research-work-item.v1"}
        or not data.get("selection_task_id")
        or not data.get("coverage")
        or data.get("selection_revision") != previous
        or data.get("selection_task_id") != accepted
        or data.get("selection_ids") != sorted(selection_ids)
        or data.get("revision_ids")
        != await repo.reconstruction_outputs(db, item.work_item_id, "paper_experiment")
    ):
        invalid("research_finding_selection_unknown")
    snapshot, inputs = await review_inputs(db, item, objective, previous)
    if (
        snapshot != data.get("objective_snapshot")
        or data.get("source_versions") != {d: r["source_version"] for d, r in inputs.items()}
        or list(inputs) != [c["document_id"] for c in data["coverage"]]
        or any(
            list(inputs[c["document_id"]]["sources"].values()) != c["source_refs"]
            for c in data["coverage"]
        )
    ):
        conflict()
    return snapshot, accepted
