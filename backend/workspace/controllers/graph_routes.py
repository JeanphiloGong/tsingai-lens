from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict

from http_api.authentication import get_current_user_id
from http_api.response import ApiResponse, make_api_response
from workspace.application.graph import service
from workspace.application.graph.nodes import (
    CitingNode,
    FindingNode,
    SourceNode,
    value_text,
)
from workspace.application.graph.projection import GraphEdge, GraphNode

router = APIRouter(prefix="/workspaces", tags=["workspace-graph"])
UserId = Annotated[str, Depends(get_current_user_id)]


class GraphPageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    root_node_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    next_cursor: str | None
    truncated: bool


class GraphAttribute(BaseModel):
    key: str
    label: str
    value: str | int | float | bool | None


class GraphNodeDetailResponse(BaseModel):
    node: GraphNode
    attribute_items: list[GraphAttribute]
    relation_counts: dict[str, int]
    relations: dict[str, list[GraphNode]]


class SourceLink(BaseModel):
    node_id: str
    document_id: str
    source_kind: str
    source_ref: str
    source_version: str
    name: str
    page: int | None
    unavailable_reason: str | None

    @staticmethod
    def from_node(node: SourceNode) -> "SourceLink":
        return SourceLink(
            node_id=node.id,
            document_id=node.locator.document_id,
            source_kind=node.locator.source_kind,
            source_ref=node.locator.source_ref,
            source_version=node.source_version,
            name=node.name,
            page=node.locator.page,
            unavailable_reason=node.state,
        )


class SourceNodeDetailResponse(GraphNodeDetailResponse):
    source: SourceLink | None


class SourceCitation(SourceLink):
    quote: str


class FindingLocation(BaseModel):
    objective_id: str
    finding_id: str


class EvidenceNodeDetailResponse(GraphNodeDetailResponse):
    sources: list[SourceCitation]


class FindingNodeDetailResponse(EvidenceNodeDetailResponse):
    finding: FindingLocation
    limitations: tuple[str, ...]
    evidence_edge_ids: tuple[str, ...]


def parse_types(value: str) -> frozenset[str]:
    return frozenset(item.strip() for item in value.split(",") if item.strip())


@router.get("/{workspace_id}/graph", response_model=ApiResponse[GraphPageResponse])
async def read_graph(
    workspace_id: str,
    user_id: UserId,
    root_node_id: Annotated[str | None, Query(min_length=1, max_length=2048)] = None,
    depth: Annotated[int | None, Query(ge=0, le=3)] = None,
    node_types: Annotated[str, Query(max_length=512)] = "",
    edge_types: Annotated[str, Query(max_length=512)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 80,
) -> Response:
    hops = depth if depth is not None else (1 if root_node_id else 0)
    result = await service.read_graph(
        workspace_id,
        user_id,
        root_node_id,
        hops,
        parse_types(node_types),
        parse_types(edge_types),
        limit,
    )
    return make_api_response(data=GraphPageResponse.model_validate(result))


@router.get(
    "/{workspace_id}/graph/nodes/{node_id}/neighbors",
    response_model=ApiResponse[GraphPageResponse],
)
async def read_neighbors(
    workspace_id: str,
    node_id: str,
    user_id: UserId,
    direction: service.NeighborDirection = "both",
    node_types: Annotated[str, Query(max_length=512)] = "",
    edge_types: Annotated[str, Query(max_length=512)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    cursor: Annotated[str | None, Query(max_length=100)] = None,
) -> Response:
    result = await service.read_neighbors(
        workspace_id,
        user_id,
        node_id,
        direction,
        parse_types(node_types),
        parse_types(edge_types),
        limit,
        cursor,
    )
    return make_api_response(data=GraphPageResponse.model_validate(result))


@router.get(
    "/{workspace_id}/graph/nodes/{node_id}",
    response_model=ApiResponse[
        FindingNodeDetailResponse
        | EvidenceNodeDetailResponse
        | SourceNodeDetailResponse
        | GraphNodeDetailResponse
    ],
)
async def read_node_detail(
    workspace_id: str, node_id: str, user_id: UserId
) -> Response:
    result = await service.read_node_detail(workspace_id, user_id, node_id)
    node = result.node
    attributes = []
    if node.state:
        attributes.append(GraphAttribute(key="state", label="Status", value=node.state))
    common = {
        "node": node,
        "attribute_items": attributes,
        "relation_counts": result.relation_counts,
        "relations": result.relations,
    }
    if isinstance(node, CitingNode):
        sources = [
            SourceCitation(**SourceLink.from_node(target).model_dump(), quote=ref.quote)
            for ref, target in node.citations
        ]
        if isinstance(node, FindingNode):
            finding = node.finding
            context = finding.scientific_context
            attributes.extend(
                GraphAttribute(
                    key=item.name,
                    label=item.name,
                    value=value_text(item.value, item.unit),
                )
                for item in (
                    *context.material,
                    *context.sample,
                    *context.process,
                    *context.test,
                )
            )
            return make_api_response(
                data=FindingNodeDetailResponse(
                    **common,
                    sources=sources,
                    finding=FindingLocation(
                        objective_id=finding.objective_id, finding_id=finding.finding_id
                    ),
                    limitations=finding.limitations,
                    evidence_edge_ids=node.evidence_edge_ids,
                )
            )
        return make_api_response(
            data=EvidenceNodeDetailResponse(**common, sources=sources)
        )
    if node.kind in {"section", "paragraph", "table", "figure"}:
        source = SourceLink.from_node(node) if isinstance(node, SourceNode) else None
        return make_api_response(data=SourceNodeDetailResponse(**common, source=source))
    return make_api_response(data=GraphNodeDetailResponse(**common))
