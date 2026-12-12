from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from typing import Literal

from document.application.source_reading import SourceLocator
from document.domain.source import SourceDocumentNode, build_source_document_tree
from document.repositories.source_repository import SourceRepo
from exceptions import RequestInvalidException
from research.repositories.objective_repository import ObjectiveRepo
from workspace.application.graph_projection import (
    GraphEdge,
    GraphNode,
    GraphProjection,
    SourceNode,
    node_id,
    source_node_id,
)
from workspace.application.workspace_service import get_workspace_for_user

NeighborDirection = Literal["in", "out", "both"]


@dataclass(frozen=True)
class GraphPage:
    root_node_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    next_cursor: str | None = None
    truncated: bool = False


@dataclass(frozen=True)
class GraphNodeDetail:
    node: GraphNode
    relation_counts: dict[str, int]
    relations: dict[str, list[GraphNode]]


def _structure_node(item: SourceDocumentNode, version: str) -> GraphNode:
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


async def read_workspace_graph(
    workspace_id: str,
    user_id: str,
    *,
    include_members: bool,
    include_structure: bool,
    center_id: str | None = None,
) -> GraphProjection:
    """Authorize the workspace before projecting any of its documents or objectives."""
    workspace = await get_workspace_for_user(workspace_id, user_id)
    root_id = node_id("workspace", workspace_id)
    graph = GraphProjection()
    graph.nodes[root_id] = GraphNode(root_id, "workspace", workspace.workspace.name)
    if not include_members:
        return graph

    document_ids: list[str] = []
    for stored in workspace.documents:
        document = stored.document
        document_ids.append(document.document_id)
        identifier = node_id("document", document.document_id)
        graph.nodes[identifier] = GraphNode(
            identifier,
            "document",
            document.filename,
            stored.status,
        )
        graph.connect(root_id, identifier, "contains_document")

    objectives = await ObjectiveRepo.list_objectives(workspace_id)
    for objective in objectives:
        identifier = node_id("objective", objective.objective_id)
        graph.nodes[identifier] = GraphNode(
            identifier,
            "objective",
            objective.question,
            objective.confirmation_status,
        )
        graph.connect(root_id, identifier, "contains_objective")

    if include_structure and document_ids:
        documents = await SourceRepo.list_documents(
            workspace_id, document_ids=tuple(document_ids)
        )
        for source in documents:
            fingerprint = source.metadata.get("source_fingerprint")
            if not fingerprint:
                continue
            version = str(fingerprint)
            tree = build_source_document_tree(
                workspace_id=workspace_id,
                document=source,
                blocks=source.blocks,
                tables=source.tables,
                figures=source.figures,
            )
            paper_id = node_id("document", source.document_id)
            ids = {tree.root_node_id: paper_id}
            for item in tree.nodes.values():
                if item.node_type not in {"section", "paragraph", "table", "figure"}:
                    continue
                node = _structure_node(item, version)
                graph.nodes[node.id] = node
                ids[item.node_id] = node.id
            for item in tree.nodes.values():
                if item.parent_id in ids and item.node_id in ids:
                    graph.connect(
                        ids[item.parent_id],
                        ids[item.node_id],
                        "contains_" + item.node_type,
                    )

    return graph


def adjacent_edges(
    graph: GraphProjection,
    center: str,
    direction: NeighborDirection,
    node_types: frozenset[str],
    edge_types: frozenset[str],
) -> list[GraphEdge]:
    found: list[GraphEdge] = []
    for edge in graph.edges.values():
        if direction != "in" and edge.source == center:
            other = edge.target
        elif direction != "out" and edge.target == center:
            other = edge.source
        else:
            continue
        if node_types and graph.nodes[other].kind not in node_types:
            continue
        if edge_types and edge.kind not in edge_types:
            continue
        found.append(edge)
    return sorted(found, key=lambda edge: (edge.kind, edge.id))


async def read_graph(
    workspace_id: str,
    user_id: str,
    root_node_id: str | None,
    depth: int,
    node_types: frozenset[str],
    edge_types: frozenset[str],
    limit: int,
) -> GraphPage:
    workspace_root = node_id("workspace", workspace_id)
    root = root_node_id or workspace_root
    graph = await read_workspace_graph(
        workspace_id,
        user_id,
        include_members=depth > 0 or root != workspace_root,
        include_structure=depth > 1 or root != workspace_root,
        center_id=root,
    )
    selected = {root: graph.require_node(root)}
    edges: dict[str, GraphEdge] = {}
    queue = deque([(root, 0)])
    truncated = False

    while queue:
        center, distance = queue.popleft()
        if distance == depth:
            continue
        for edge in adjacent_edges(graph, center, "both", node_types, edge_types):
            other = edge.target if edge.source == center else edge.source
            if other not in selected:
                if len(selected) >= limit:
                    truncated = True
                    continue
                selected[other] = graph.nodes[other]
                queue.append((other, distance + 1))
            edges[edge.id] = edge

    return GraphPage(
        root, list(selected.values()), list(edges.values()), truncated=truncated
    )


async def read_neighbors(
    workspace_id: str,
    user_id: str,
    center: str,
    direction: NeighborDirection,
    node_types: frozenset[str],
    edge_types: frozenset[str],
    limit: int,
    cursor: str | None,
) -> GraphPage:
    graph = await read_workspace_graph(
        workspace_id,
        user_id,
        include_members=True,
        include_structure=center != node_id("workspace", workspace_id),
        center_id=center,
    )
    node = graph.require_node(center)
    groups: dict[str, list[GraphEdge]] = {}
    for edge in adjacent_edges(graph, center, direction, node_types, edge_types):
        other = edge.target if edge.source == center else edge.source
        if other != center:
            groups.setdefault(other, []).append(edge)

    scope = [
        workspace_id,
        center,
        direction,
        sorted(node_types),
        sorted(edge_types),
        limit,
        list(groups),
    ]
    fingerprint = sha256(dumps(scope, separators=(",", ":")).encode()).hexdigest()
    offset = 0
    if cursor is not None:
        digest, _, position = cursor.partition(".")
        if (
            digest != fingerprint
            or not position.isascii()
            or not position.isdigit()
            or len(position) > 12
        ):
            raise RequestInvalidException(data={"code": "invalid_graph_cursor"})
        offset = int(position)
        if offset >= len(groups):
            raise RequestInvalidException(data={"code": "invalid_graph_cursor"})

    neighbors = list(groups)[offset : offset + limit]
    next_offset = offset + limit
    next_cursor = f"{fingerprint}.{next_offset}" if next_offset < len(groups) else None
    return GraphPage(
        center,
        [node, *(graph.nodes[identifier] for identifier in neighbors)],
        [edge for identifier in neighbors for edge in groups[identifier]],
        next_cursor,
    )


async def read_node_detail(
    workspace_id: str, user_id: str, center: str
) -> GraphNodeDetail:
    graph = await read_workspace_graph(
        workspace_id,
        user_id,
        include_members=True,
        include_structure=center != node_id("workspace", workspace_id),
        center_id=center,
    )
    node = graph.require_node(center)
    groups: dict[str, dict[str, GraphNode]] = {}
    for edge in adjacent_edges(graph, center, "both", frozenset(), frozenset()):
        other = edge.target if edge.source == center else edge.source
        groups.setdefault(edge.kind, {})[other] = graph.nodes[other]

    return GraphNodeDetail(
        node,
        {kind: len(items) for kind, items in groups.items()},
        {kind: list(items.values())[:5] for kind, items in groups.items()},
    )
