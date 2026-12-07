from __future__ import annotations

import re
from typing import Any

import pandas as pd

from document.domain.source import (
    SourceBlock,
    update_heading_stack,
)
from infra.source.mapping.values import normalize_optional_text
from infra.source.artifact_bundle import source_block_payload
from infra.source.contracts.artifact_schemas import BLOCKS_FINAL_COLUMNS
from infra.source.mapping.layout_binding import (
    first_bbox,
    first_page,
    normalize_label,
)
from infra.source.mapping.text_quality import is_garbled_pdf_text

_SECTION_HEADER_MARKER = re.compile(
    r"(?P<heading>\b\d+(?:\.\d+)+\.\s+[A-Za-z][^.!?\n]{1,100}?)"
    r"(?=\s+(?:The|This|These|In|For|Figure|Table|A|An)\b)"
)


def build_pdf_blocks(
    *,
    document_id: str,
    title: str,
    text_items: list[dict[str, Any]],
    figure_caption_refs: set[str],
    table_caption_refs: set[str],
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    heading_stack: list[str] = []
    order = 1
    saw_title = False

    if not any(str(item.get("label") or "").lower() == "title" for item in text_items) and title:
        rows.append(
            source_block_payload(
                SourceBlock(
                    block_id=f"blk_{document_id}_{order}",
                    document_id=document_id,
                    block_type="title",
                    text=title,
                    block_order=order,
                    heading_path=title,
                    heading_level=0,
                )
            )
        )
        order += 1

    for item in text_items:
        label = str(item["label"] or "").lower()
        if label == "title":
            saw_title = True
        block_type = _map_docling_block_type(
            label,
            item["text"],
            caption_ref=item.get("ref"),
            figure_caption_refs=figure_caption_refs,
            table_caption_refs=table_caption_refs,
        )
        heading_path: str | None = None
        heading_level: int | None = None
        if block_type == "heading":
            heading_level = _infer_heading_level_from_text(item["text"])
            heading_stack = update_heading_stack(heading_stack, item["text"], heading_level)
            heading_path = " > ".join(heading_stack)
        elif block_type == "title":
            heading_path = item["text"]
        else:
            heading_path = " > ".join(heading_stack) if heading_stack else None
        block_id = f"blk_{document_id}_{order}"
        rows.append(
            source_block_payload(
                SourceBlock(
                    block_id=block_id,
                    document_id=document_id,
                    block_type=block_type,
                    text=item["text"],
                    block_order=order,
                    text_unit_ids=tuple(
                        [item["text_unit_id"]] if item.get("text_unit_id") else []
                    ),
                    page=item["page"],
                    heading_path=heading_path,
                    heading_level=heading_level,
                )
            )
        )
        item["block_id"] = block_id
        item["heading_path"] = heading_path
        order += 1

    if not saw_title and title and not rows:
        rows.append(
            source_block_payload(
                SourceBlock(
                    block_id=f"blk_{document_id}_{order}",
                    document_id=document_id,
                    block_type="title",
                    text=title,
                    block_order=order,
                    heading_path=title,
                    heading_level=0,
                )
            )
        )

    return pd.DataFrame(rows, columns=BLOCKS_FINAL_COLUMNS)


def collect_caption_ref_sets(document: Any) -> tuple[set[str], set[str]]:
    figure_caption_refs: set[str] = set()
    table_caption_refs: set[str] = set()
    for picture in getattr(document, "pictures", []) or []:
        for ref in getattr(picture, "captions", []) or []:
            cref = normalize_optional_text(getattr(ref, "cref", None))
            if cref is not None:
                figure_caption_refs.add(cref)
    for table in getattr(document, "tables", []) or []:
        for ref in getattr(table, "captions", []) or []:
            cref = normalize_optional_text(getattr(ref, "cref", None))
            if cref is not None:
                table_caption_refs.add(cref)
    return figure_caption_refs, table_caption_refs


def collect_pdf_text_items(document: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    figure_caption_refs, table_caption_refs = collect_caption_ref_sets(document)
    caption_refs = figure_caption_refs | table_caption_refs
    figure_regions = _collect_figure_regions(document)
    table_regions = _collect_table_regions(document)
    for index, item in enumerate(getattr(document, "texts", []) or []):
        text = str(getattr(item, "text", "") or "").strip()
        if not text or is_garbled_pdf_text(text):
            continue
        ref = f"#/texts/{index}"
        label = (normalize_label(getattr(item, "label", None)) or "").lower()
        if label in {"page_header", "page_footer"} and ref not in caption_refs:
            continue
        provenance = getattr(item, "prov", None)
        page = first_page(provenance)
        bbox = first_bbox(provenance)
        if ref not in caption_refs and _is_inside_figure(page, bbox, figure_regions):
            continue
        rows.extend(
            _split_table_mixed_item(
                item={
                    "index": index,
                    "ref": ref,
                    "text": text,
                    "label": label,
                    "page": page,
                    "bbox": bbox,
                },
                table_regions=table_regions,
                caption_refs=caption_refs,
            )
        )
    return rows


def _collect_table_regions(document: Any) -> list[tuple[int, Any]]:
    regions: list[tuple[int, Any]] = []
    for table in getattr(document, "tables", []) or []:
        provenance = getattr(table, "prov", None)
        page = first_page(provenance)
        bbox = first_bbox(provenance)
        if page is not None and bbox is not None:
            regions.append((page, bbox))
    return regions


def _split_table_mixed_item(
    *,
    item: dict[str, Any],
    table_regions: list[tuple[int, Any]],
    caption_refs: set[str],
) -> list[dict[str, Any]]:
    if item["ref"] in caption_refs or not _overlaps_table_region(item, table_regions):
        return [item]
    match = _SECTION_HEADER_MARKER.search(item["text"])
    if match is None or match.start() == 0:
        return [item]
    heading = match.group("heading").strip()
    body = item["text"][match.end() :].strip()
    if not heading or not body:
        return [item]
    source_ref = item["ref"]
    return [
        {
            **item,
            "ref": f"{source_ref}:heading",
            "text": heading,
            "label": "section_header",
            "source_ref": source_ref,
        },
        {
            **item,
            "ref": f"{source_ref}:body",
            "text": body,
            "source_ref": source_ref,
        },
    ]


def _overlaps_table_region(
    item: dict[str, Any],
    table_regions: list[tuple[int, Any]],
) -> bool:
    page = item.get("page")
    bbox_coords = _bbox_coords(item.get("bbox"))
    if page is None or bbox_coords is None:
        return False
    left, top, right, bottom = bbox_coords
    for table_page, table_bbox in table_regions:
        if table_page != page:
            continue
        table_coords = _bbox_coords(table_bbox)
        if table_coords is None:
            continue
        table_left, table_top, table_right, table_bottom = table_coords
        if not (
            max(left, right) < min(table_left, table_right)
            or max(table_left, table_right) < min(left, right)
            or max(top, bottom) < min(table_top, table_bottom)
            or max(table_top, table_bottom) < min(top, bottom)
        ):
            return True
    return False


def _collect_figure_regions(
    document: Any,
) -> list[tuple[int, Any]]:
    regions: list[tuple[int, Any]] = []
    for picture in getattr(document, "pictures", []) or []:
        provenance = getattr(picture, "prov", None)
        page = first_page(provenance)
        bbox = first_bbox(provenance)
        if page is not None and bbox is not None:
            regions.append((page, bbox))
    return regions


def _is_inside_figure(
    page: int | None,
    bbox: Any | None,
    figure_regions: list[tuple[int, Any]],
) -> bool:
    if page is None or bbox is None:
        return False
    for figure_page, figure_bbox in figure_regions:
        if figure_page != page:
            continue
        bbox_coords = _bbox_coords(bbox)
        figure_coords = _bbox_coords(figure_bbox)
        if bbox_coords is None or figure_coords is None:
            continue
        left, top, right, bottom = bbox_coords
        figure_left, figure_top, figure_right, figure_bottom = figure_coords
        if min(left, right) >= min(figure_left, figure_right) and max(
            left, right
        ) <= max(figure_left, figure_right) and min(top, bottom) >= min(
            figure_top, figure_bottom
        ) and max(top, bottom) <= max(figure_top, figure_bottom):
            return True
    return False


def _bbox_coords(value: Any) -> tuple[float, float, float, float] | None:
    try:
        return (
            float(getattr(value, "l")),
            float(getattr(value, "t")),
            float(getattr(value, "r")),
            float(getattr(value, "b")),
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _map_docling_block_type(
    label: str,
    text: str,
    *,
    caption_ref: str | None,
    figure_caption_refs: set[str],
    table_caption_refs: set[str],
) -> str:
    lowered = str(label or "").lower()
    if lowered == "title":
        return "title"
    if lowered in {"section_header", "heading"}:
        return "heading"
    if "caption" in lowered:
        if caption_ref and caption_ref in figure_caption_refs:
            return "figure_caption"
        if caption_ref and caption_ref in table_caption_refs:
            return "table_caption"
        normalized_text = " ".join(str(text or "").split()).lower()
        if normalized_text.startswith(("table ", "tab. ")):
            return "table_caption"
        if normalized_text.startswith(("figure ", "fig. ", "fig ")):
            return "figure_caption"
        return "figure_caption"
    if "list" in lowered:
        return "list_item"
    return "paragraph"


def _infer_heading_level_from_text(text: str) -> int:
    normalized = " ".join(str(text or "").split())
    if not normalized:
        return 1
    parts = normalized.split(maxsplit=1)
    if parts and all(part.isdigit() for part in parts[0].split(".")):
        return len(parts[0].split("."))
    return 1
