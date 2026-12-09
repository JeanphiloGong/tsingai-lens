"""Request-local Source labels used by PaperExperiment authoring."""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def build_source_catalog(
    *,
    document_id: str,
    source_fingerprint: str,
    source_payloads: Sequence[Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    catalog: dict[str, Mapping[str, Any]] = {}
    seen_refs: set[str] = set()
    for raw in source_payloads:
        source_ref = str(raw.get("source_ref") or "").strip()
        if not source_ref or source_ref in seen_refs:
            continue
        quote = str(
            raw.get("quote")
            or raw.get("text")
            or raw.get("table_markdown")
            or raw.get("caption_text")
            or raw.get("figure_text")
            or ""
        ).strip()
        if not quote:
            raise ValueError(f"source payload {source_ref} has no reviewable quote")
        seen_refs.add(source_ref)
        label = f"S{len(catalog) + 1:03d}"
        catalog[label] = {
            "document_id": document_id,
            "source_fingerprint": source_fingerprint,
            "source_kind": str(raw.get("source_kind") or "text_window"),
            "source_ref": source_ref,
            "quote": quote,
        }
    return catalog
