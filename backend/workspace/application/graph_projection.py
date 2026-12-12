from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from json import dumps

from document.application.source_reading import SourceLocator
from exceptions import ResourceNotFoundException


def node_id(kind: str, *identity: str | int) -> str:
    value = dumps([kind, *identity], ensure_ascii=False, separators=(",", ":"))
    return urlsafe_b64encode(value.encode()).decode().rstrip("=")


def source_node_id(
    document_id: str,
    source_version: str,
    source_kind: str,
    source_ref: str,
) -> str:
    """Identify a location within a particular parse of a document."""
    return node_id("source", document_id, source_version, source_kind, source_ref)


@dataclass(frozen=True)
class GraphNode:
    id: str
    kind: str
    name: str
    state: str | None = None


@dataclass(frozen=True, kw_only=True)
class SourceNode(GraphNode):
    locator: SourceLocator
    source_version: str


@dataclass(frozen=True)
class GraphEdge:
    source: str
    target: str
    kind: str
    id: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "id", node_id("edge", self.kind, self.source, self.target)
        )


@dataclass(frozen=True)
class GraphAttribute:
    key: str
    label: str
    value: str | int | float | bool | None


@dataclass
class GraphProjection:
    nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: dict[str, GraphEdge] = field(default_factory=dict)

    def require_node(self, identifier: str) -> GraphNode:
        node = self.nodes.get(identifier)
        if node is None:
            raise ResourceNotFoundException(
                "Graph node not found.",
                data={"code": "graph_node_not_found"},
            )
        return node

    def connect(self, source: str, target: str, kind: str) -> str:
        edge = GraphEdge(source, target, kind)
        self.edges[edge.id] = edge
        return edge.id
