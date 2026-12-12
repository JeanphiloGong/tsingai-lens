from dataclasses import dataclass

from document.application.source_reading import SourceLocator
from document.domain.source import SourceDocumentNode
from research.domain.finding import Finding
from research.domain.paper_experiment import SourceReference
from workspace.application.graph.projection import GraphNode, node_id


@dataclass(frozen=True, kw_only=True)
class SourceNode(GraphNode):
    locator: SourceLocator
    source_version: str


@dataclass(frozen=True, kw_only=True)
class CitingNode(GraphNode):
    citations: tuple[tuple[SourceReference, SourceNode], ...]


@dataclass(frozen=True, kw_only=True)
class FindingNode(CitingNode):
    finding: Finding
    evidence_edge_ids: tuple[str, ...]


def value_text(value: object, unit: str | None = None) -> str:
    if not unit:
        return str(value)
    return f"{value}%" if unit == "%" else f"{value} {unit}"


def source_node_id(
    document_id: str,
    source_version: str,
    source_kind: str,
    source_ref: str,
) -> str:
    """Identify a location within a particular parse of a document."""
    return node_id("source", document_id, source_version, source_kind, source_ref)


def structure_node(item: SourceDocumentNode, version: str) -> GraphNode:
    name = (item.title or "").strip()
    if item.node_type in {"paragraph", "figure"} and item.text:
        name = " ".join(item.text.split())[:160] or name
    name = name or item.node_type.title()
    ref = item.source_ref_id
    kind = "text_window" if item.source_ref_kind == "block" else item.source_ref_kind
    if not ref or kind not in {"text_window", "table", "figure"}:
        identifier = node_id(
            "document_structure", item.document_id, version, item.node_id
        )
        return GraphNode(identifier, item.node_type, name)

    return SourceNode(
        source_node_id(item.document_id, version, kind, ref),
        item.node_type,
        name,
        source_version=version,
        locator=SourceLocator(
            document_id=item.document_id,
            source_kind=kind,
            source_ref=ref,
            source_type="text" if kind == "text_window" else kind,
            page=item.page_start,
            heading_path=" / ".join(item.heading_path) or None,
        ),
    )
