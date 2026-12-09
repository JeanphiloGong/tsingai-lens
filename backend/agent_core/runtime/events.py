"""Events and safe summaries emitted from one direct Task execution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from hashlib import sha256
from typing import Any

from agent_core.domain.models import Operation


ExecutionEvent = dict[str, object]
EventSink = Callable[[ExecutionEvent], Awaitable[None]]

_SAFE_HREF_PREFIXES = ("/workspaces/", "/api/v1/workspaces/")
_MAX_ARTIFACTS = 16
_RESOURCE_KIND = {
    "document": "source",
    "source": "source",
    "table": "table",
    "figure": "figure",
    "image": "image",
}


def operation_activity(operation: Operation) -> dict[str, object]:
    result = operation.result if isinstance(operation.result, Mapping) else {}
    data = result.get("data") if isinstance(result.get("data"), Mapping) else {}
    excerpt = next(
        (
            str(data[key]).strip()
            for key in ("content", "table_markdown", "source_excerpt", "excerpt")
            if isinstance(data.get(key), str) and str(data[key]).strip()
        ),
        None,
    )
    error_code = result.get("error_code") or operation.error_code
    if operation.status == "failed":
        summary = str(error_code or "operation_failed")
    elif operation.name == "read_source":
        summary = _source_summary(data)
    elif operation.name == "inspect_table":
        summary = _table_summary(data)
    elif operation.name == "search_sources":
        matches = data.get("matches")
        summary = f"Found {len(matches)} candidate Sources" if isinstance(matches, list) else "Search completed"
    else:
        summary = "Operation completed"
    return {
        "summary": summary,
        "context": _operation_context(data, operation.name),
        "excerpt": excerpt[:520] if excerpt else None,
        "result_truncated": bool(
            data.get("content_truncated")
            or data.get("output_truncated")
            or (excerpt is not None and len(excerpt) > 520)
        ),
        "artifacts": _artifacts(operation, result, data),
    }


def _artifacts(
    operation: Operation,
    result: Mapping[str, Any],
    data: Mapping[str, Any],
) -> list[dict[str, object]]:
    if operation.status != "succeeded":
        return []

    records: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for reference in _mapping_values(result.get("resource_refs")):
        if len(records) >= _MAX_ARTIFACTS:
            break
        href = _safe_href(reference.get("href"))
        if href is None:
            continue
        kind = _RESOURCE_KIND.get(str(reference.get("resource_type") or "").lower(), "text")
        image_url = None
        if reference.get("resource_type") == "source":
            if operation.name == "inspect_table":
                kind = "table"
            elif operation.name == "read_source" and data.get("source_kind") in ("table", "figure"):
                kind = data["source_kind"]
                if kind == "figure":
                    image_url = _safe_href(data.get("image_url"))
        if (kind, href) in seen:
            continue
        seen.add((kind, href))
        records.append(
            _artifact(
                operation.operation_id,
                len(records),
                kind=kind,
                title=_artifact_title(data, kind),
                summary=_artifact_summary(data, kind),
                href=href,
                image_url=image_url,
                alt=_artifact_title(data, kind) if image_url else None,
                data=data,
            )
        )

    images = data.get("images")
    if isinstance(images, list):
        for image in images:
            if len(records) >= _MAX_ARTIFACTS:
                break
            if not isinstance(image, Mapping):
                continue
            image_url = _safe_href(image.get("src") or image.get("url") or image.get("href"))
            if image_url is None or ("image", image_url) in seen:
                continue
            seen.add(("image", image_url))
            alt = _text(image.get("alt")) or _artifact_title(data, "image")
            records.append(
                _artifact(
                    operation.operation_id,
                    len(records),
                    kind="image",
                    title=alt,
                    summary="Image from " + (_text(data.get("document_title")) or "Source"),
                    href=image_url,
                    image_url=image_url,
                    alt=alt,
                    data=data,
                )
            )
    return records


def _mapping_values(value: object) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(item for item in value if isinstance(item, Mapping))


def _safe_href(value: object) -> str | None:
    href = _text(value)
    return href if href.startswith(_SAFE_HREF_PREFIXES) else None


def _text(value: object) -> str:
    return str(value).strip() if isinstance(value, str) else ""


def _artifact_title(data: Mapping[str, Any], kind: str) -> str:
    if kind == "table":
        return _text(data.get("caption")) or _text(data.get("table_ref")) or "Table"
    if kind in {"figure", "image"}:
        return _text(data.get("figure_label")) or _text(data.get("caption")) or "Figure"
    title = _text(data.get("document_title")) or _text(data.get("title"))
    return " · ".join(part for part in (title, _text(data.get("heading_path"))) if part) or "Source"


def _artifact_summary(data: Mapping[str, Any], kind: str) -> str:
    if kind == "table":
        return _table_summary(data)
    if kind in {"source", "figure"}:
        return _source_summary(data)
    return "Operation result"


def _artifact(
    operation_id: str,
    index: int,
    *,
    kind: str,
    title: str,
    summary: str,
    href: str,
    image_url: str | None,
    alt: str | None,
    data: Mapping[str, Any],
) -> dict[str, object]:
    identity = f"{operation_id}:{index}:{href}"
    artifact_id = "artifact_" + sha256(identity.encode("utf-8")).hexdigest()[:16]
    return {
        "artifact_id": artifact_id,
        "kind": kind,
        "title": title,
        "summary": summary,
        "href": href,
        "image_url": image_url,
        "alt": alt,
        "page": data.get("page"),
        "heading_path": _text(data.get("heading_path")) or None,
        "caption": _text(data.get("caption")) or None,
    }


def _source_summary(data: Mapping[str, Any]) -> str:
    title = str(data.get("document_title") or data.get("title") or "Source").strip()
    heading = str(data.get("heading_path") or "").strip()
    page = data.get("page")
    location = " · ".join(
        part for part in (title, heading, f"p. {page}" if page is not None else "") if part
    )
    return f"Read {location or 'Source'}"


def _table_summary(data: Mapping[str, Any]) -> str:
    label = str(data.get("caption") or data.get("table_ref") or "table").strip()
    page = data.get("page")
    return f"Inspected {label}" + (f" · p. {page}" if page is not None else "")


def _operation_context(data: Mapping[str, Any], name: str) -> str:
    document = data.get("document") if isinstance(data.get("document"), Mapping) else {}
    title = str(
        data.get("document_title")
        or data.get("title")
        or document.get("title")
        or ""
    ).strip()
    location = str(
        data.get("heading_path")
        or data.get("source_kind")
        or data.get("source_ref")
        or data.get("table_ref")
        or ""
    ).strip()
    page = data.get("page")
    page_text = f"p. {page}" if page is not None else ""
    return " · ".join(part for part in (title, location, page_text) if part) or name


__all__ = ["EventSink", "ExecutionEvent", "operation_activity"]
