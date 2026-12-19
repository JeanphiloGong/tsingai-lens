"""Source-grounded Agent authoring for one paper's experiment revisions."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Mapping

from research.application.results import experiment_analysis_writer
from research.application.results.experiment_analysis_writer import (
    ExperimentAnalysisWriteResult,
)
from research.application.results.paper_experiment_contract import (
    PaperExperimentDraftValidationError,
    ReconciledPaperExperimentOutput,
    parse_paper_experiment_response,
    prepare_model_output,
)
from research.application.results.source_bundle import build_source_catalog
from workspace.application import workspace_service
from infra.persistence.database import AsyncSessionLocal
from infra.source.artifact_bundle import source_table_payload


@dataclass(frozen=True)
class PreparedPaperExperimentDraft:
    workspace_id: str
    output: ReconciledPaperExperimentOutput
    source_fingerprint: str
    draft_digest: str
    source_digests: Mapping[tuple[str, str], str]
    source_version: str | None


class PaperExperimentAuthoringError(ValueError):
    """A recoverable PaperExperiment authoring prerequisite failed."""

    error_code = "paper_experiment_authoring_failed"


class PaperExperimentDraftEmptyError(PaperExperimentAuthoringError):
    error_code = "paper_experiment_draft_empty"


class PaperExperimentSourceChangedError(PaperExperimentAuthoringError):
    error_code = "paper_experiment_source_changed"


def _canonical_digest(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(encoded.encode("utf-8")).hexdigest()


def _source_digest_map(
    payloads: tuple[Mapping[str, Any], ...]
) -> dict[tuple[str, str], str]:
    return {
        (str(source["source_kind"]), str(source["source_ref"])): sha256(
            str(source["_canonical_content"]).encode("utf-8")
        ).hexdigest()
        for source in payloads
    }


def complete_source_reads(
    records: Iterable[tuple[str, Mapping[str, Any]]],
) -> set[tuple[str, str, str, str, str]]:
    """Only whole Sources from one parsed version count as reading receipts."""
    completed = set()
    pages = {}
    for name, result in records:
        data = result.get("data")
        if not isinstance(data, Mapping) or not data.get("source_version"):
            continue
        if name == "inspect_document_sources":
            document_id = data.get("document", {}).get("document_id")
            for source in data.get("sources", []):
                if source.get("content_truncated") is False:
                    completed.add(
                        (
                            document_id,
                            source.get("source_kind"),
                            source.get("source_ref"),
                            data["source_version"],
                            source.get("source_digest"),
                        )
                    )
            continue
        if name not in {"inspect_table", "read_source"}:
            continue
        table = name == "inspect_table"
        identity = (
            data.get("document_id"),
            "table" if table else data.get("source_kind"),
            data.get("table_ref" if table else "source_ref"),
            data["source_version"],
            data.get("source_digest"),
        )
        if not all(identity):
            continue
        if table:
            if data.get("complete_table") and data.get("content_truncated") is False:
                completed.add(identity)
                continue
            start = data.get("row_offset")
            count = data.get("returned_row_count")
            total = data.get("data_row_count")
        else:
            content = data.get("content")
            if not isinstance(content, str) or not content:
                continue
            start = data.get("offset", data.get("content_offset", 0))
            count = len(content)
            total = data.get("canonical_length")
            if total is None:
                # A v1 read did not carry a total. Only a full, digest-matching node qualifies.
                if (
                    start == 0
                    and data.get("next_offset") is None
                    and not data.get("content_truncated")
                    and sha256(content.encode()).hexdigest() == identity[-1]
                ):
                    completed.add(identity)
                continue
        if (
            all(type(n) is int for n in (start, count, total))
            and 0 <= start < start + count <= total
        ):
            pages.setdefault((identity, name, total), []).append((start, start + count))
    for (identity, _, total), intervals in pages.items():
        covered = 0
        for start, end in sorted(intervals):
            if start > covered:
                break
            covered = max(covered, end)
            if covered == total:
                completed.add(identity)
                break
    return completed


def _source_payloads(document: Any) -> tuple[Mapping[str, Any], ...]:
    payloads: list[Mapping[str, Any]] = []
    for block in sorted(document.blocks, key=lambda item: item.block_order):
        if str(block.text or "").strip():
            payloads.append(
                {
                    "source_type": "text",
                    "source_kind": "text_window",
                    "source_ref": block.block_id,
                    "page": block.page,
                    "heading_path": block.heading_path,
                    "block_type": str(block.block_type or "paragraph"),
                    "quote": str(block.text or ""),
                    "_canonical_content": str(block.text or ""),
                }
            )
    for table in sorted(document.tables, key=lambda item: item.table_order):
        record = source_table_payload(table)
        payloads.append(
            {
                "source_type": "table",
                "source_kind": "table",
                "source_ref": table.table_id,
                "page": table.page,
                "heading_path": table.heading_path,
                "caption": table.caption_text,
                "row_count": table.row_count,
                "column_count": table.col_count,
                "quote": str(record.get("table_markdown") or "").strip(),
                "_canonical_content": str(record.get("table_markdown") or "").strip(),
            }
        )
    for figure in sorted(document.figures, key=lambda item: item.figure_order):
        if str(figure.caption_text or "").strip():
            payloads.append(
                {
                    "source_type": "figure",
                    "source_kind": "figure",
                    "source_ref": figure.figure_id,
                    "page": figure.page,
                    "heading_path": figure.heading_path,
                    "figure_label": figure.figure_label,
                    "quote": str(figure.caption_text or ""),
                    "_canonical_content": str(figure.caption_text or ""),
                }
            )
    return tuple(payloads)


from document.repositories.source_repository import SourceRepo


async def prepare_paper_experiment_draft(
    *,
    workspace_id: str,
    user_id: str,
    document_id: str,
    raw_draft: Mapping[str, Any],
) -> PreparedPaperExperimentDraft:
    await workspace_service.get_workspace_for_user(workspace_id, user_id)
    document = await SourceRepo.read_document(workspace_id, document_id)
    if document is None:
        raise FileNotFoundError(
            f"prepared Source document not found: {workspace_id}/{document_id}"
        )
    document_record = await workspace_service.get_document(workspace_id, document_id)
    source_fingerprint = str(
        document_record.preparation_fingerprint
        or document_record.source_fingerprint
        or document.metadata.get("source_fingerprint")
        or ""
    ).strip()
    if not source_fingerprint:
        raise ValueError("prepared Source document has no fingerprint")
    source_payloads = _source_payloads(document)
    source_catalog = build_source_catalog(
        document_id=document_id,
        source_fingerprint=source_fingerprint,
        source_payloads=source_payloads,
    )
    try:
        output = parse_paper_experiment_response(
            raw_draft,
            document_id=document_id,
            source_fingerprint=source_fingerprint,
            source_labels=source_catalog,
        )
        reconciled = prepare_model_output(output)
    except PaperExperimentDraftValidationError:
        raise
    except ValueError as exc:
        detail = " ".join(str(exc).split())
        path = detail.split(" ", 1)[0] if detail.startswith("experiments[") else None
        raise PaperExperimentDraftValidationError(
            detail or "PaperExperiment draft failed deterministic validation.",
            validation_path=path,
        ) from exc
    if not reconciled.output.experiments and not (
        not raw_draft.get("experiments")
        and raw_draft.get("source_labels")
        and isinstance(raw_draft.get("screening_note"), str)
        and raw_draft["screening_note"].strip()
    ):
        raise PaperExperimentDraftEmptyError(
            "Agent draft contains no source-supported experiment"
        )
    digest = _canonical_digest(
        {
            "workspace_id": workspace_id,
            "document_id": document_id,
            "source_fingerprint": source_fingerprint,
            "source_catalog": source_catalog,
            "draft": raw_draft,
        }
    )
    return PreparedPaperExperimentDraft(
        workspace_id=workspace_id,
        output=reconciled,
        source_fingerprint=source_fingerprint,
        draft_digest=digest,
        source_digests=_source_digest_map(source_payloads),
        source_version=document.metadata.get("source_fingerprint"),
    )


async def write_prepared_paper_experiments(
    *,
    prepared: PreparedPaperExperimentDraft,
    workspace_id: str,
    created_by: str,
) -> ExperimentAnalysisWriteResult:
    if not prepared.output.output.experiments:
        raise PaperExperimentDraftEmptyError("Screening cannot create an experiment")
    if prepared.workspace_id != workspace_id:
        raise ValueError("prepared paper experiment belongs to another workspace")
    await workspace_service.get_workspace_for_user(workspace_id, created_by)
    document_record = await workspace_service.get_document(
        workspace_id, prepared.output.output.document_id
    )
    document = await SourceRepo.read_document(
        workspace_id, prepared.output.output.document_id
    )
    if document is None:
        raise FileNotFoundError("prepared Source document is no longer available")
    current_fingerprint = str(
        document_record.preparation_fingerprint
        or document_record.source_fingerprint
        or document.metadata.get("source_fingerprint")
        or ""
    ).strip()
    if current_fingerprint != prepared.source_fingerprint:
        raise PaperExperimentSourceChangedError(
            "prepared paper experiment source fingerprint changed; review it again"
        )
    current_digests = _source_digest_map(_source_payloads(document))
    if current_digests != dict(prepared.source_digests):
        raise PaperExperimentSourceChangedError(
            "prepared paper experiment Source content changed; review it again"
        )
    async with AsyncSessionLocal() as db, db.begin():
        return await experiment_analysis_writer.write_paper_experiment_revisions(
            experiment_outputs=(prepared.output,),
            created_by=created_by,
            db=db,
        )


__all__ = [
    "PaperExperimentAuthoringError",
    "PaperExperimentDraftEmptyError",
    "PaperExperimentSourceChangedError",
    "PreparedPaperExperimentDraft",
    "complete_source_reads",
    "prepare_paper_experiment_draft",
    "write_prepared_paper_experiments",
]
