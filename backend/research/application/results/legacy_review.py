"""Interpret only verifiable v1 read operations and local references."""

from hashlib import sha256
import json

from pydantic import ValidationError
from research.application.authoring.paper_experiment_authoring_service import (
    complete_source_reads,
)
from research.application.results.paper_experiment_contract import _collect_source_labels
from research.application.results.selection_proposal_contract import SelectionProposalEntry
from research.application.results.evidence_review import facts, invalid


def recover_reads(batch, checkpoint):
    # Only successful reads preceding this document's accepted draft are evidence.
    records = []
    end = None
    for op in checkpoint.get("operations", []):
        if not isinstance(op, dict) or op.get("status") != "succeeded":
            continue
        result = op.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
            continue
        data = result["data"]
        if (
            op.get("name") == "propose_paper_experiment_draft"
            and data.get("document_id") == batch["document_id"]
            and data.get("draft") == batch["draft"]
        ):
            end = len(records)
        elif op.get("name") in {"read_source", "inspect_document_sources", "inspect_table"}:
            records.append((op["name"], result))
    if end is None:
        invalid("research_selection_reference_invalid")
    reads = {}
    for doc, kind, ref, version, digest in complete_source_reads(records[:end]):
        if doc == batch["document_id"]:
            reads.setdefault((kind, ref), set()).add((version, digest))
    versions, digests = set(), {}
    for label in _collect_source_labels(batch["draft"]):
        ref = batch["source_labels"][label]
        matches = reads.get((ref["source_kind"], ref["source_ref"]), set())
        if len(matches) != 1:
            invalid("research_selection_reference_invalid")
        version, digest = next(iter(matches))
        versions.add(version)
        digests[label] = digest
    if len(versions) != 1:
        invalid("research_selection_reference_invalid")
    return dict(batch, source_version=versions.pop(), read_digests=digests)


def recover_selection(raw, reviewed, revisions):
    if "coverage" in raw or not raw["selections"] or len(raw["selections"]) > 100:
        invalid("research_selection_proposal_invalid")
    try:
        entries = [SelectionProposalEntry.model_validate(x) for x in raw["selections"]]
    except ValidationError:
        invalid("research_selection_proposal_invalid")
    encoded = json.dumps(
        {"selections": [e.model_dump(mode="json") for e in entries]},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    if sha256(encoded.encode()).hexdigest() != raw.get("proposal_digest"):
        invalid("research_selection_proposal_invalid")
    checked = [facts(entry, revisions) for entry in entries]
    if {rev.document_id for rev, _, _ in checked} != set(reviewed):
        invalid()
    if not checked or len(
        {
            (e.experiment_key, e.outcome, tuple(e.measurement_keys), tuple(e.comparison_keys))
            for e in entries
        }
    ) != len(entries):
        invalid("research_selection_proposal_invalid")
    limited = all(
        not cs
        and ms
        and all(
            m.binding_status in {"uncertain", "partial"} and m.value is None and m.result_text
            for m in ms
        )
        for _, ms, cs in checked
    )
    rows = []
    for doc in reviewed:
        notes, reasons = [], []
        for entry, (rev, ms, _) in zip(entries, checked, strict=True):
            if rev.document_id != doc:
                continue
            reasons.append(entry.reason)
            if not limited:
                continue
            # Missing scope must be explicit in the frozen reconstruction, independently of binding.
            missing = [
                issue["detail"]
                for issue in rev.unresolved_issues
                if issue.get("kind") == "coverage_incomplete"
                and isinstance(issue.get("detail"), str)
                and issue["detail"].strip()
            ]
            if not missing or not entry.missing_context:
                invalid()
            reasons.extend(missing)
            for m in ms:
                notes.append(
                    dict(
                        experiment_key=entry.experiment_key,
                        measurement_key=m.measurement_key,
                        statement=m.result_text,
                        limitations=missing + entry.missing_context + entry.limitations,
                    )
                )
        rows.append(
            dict(
                document_id=doc,
                status="incomplete" if limited else "selected",
                reason=" / ".join(dict.fromkeys(reasons)),
                observations=notes,
            )
        )
    return dict(coverage=rows, selections=[] if limited else raw["selections"])
