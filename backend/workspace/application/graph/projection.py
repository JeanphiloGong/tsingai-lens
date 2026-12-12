from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from json import dumps

from exceptions import ResourceNotFoundException


def node_id(kind: str, *identity: str | int) -> str:
    value = dumps([kind, *identity], ensure_ascii=False, separators=(",", ":"))
    return urlsafe_b64encode(value.encode()).decode().rstrip("=")


@dataclass(frozen=True)
class GraphNode:
    id: str
    kind: str
    name: str
    state: str | None = None


@dataclass(frozen=True)
class GraphEdge:
    id: str
    source: str
    target: str
    kind: str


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
        edge_id = node_id("edge", kind, source, target)
        self.edges[edge_id] = GraphEdge(edge_id, source, target, kind)
        return edge_id
