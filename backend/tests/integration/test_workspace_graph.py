from dataclasses import replace

import pytest
from httpx import ASGITransport, AsyncClient

from document.domain.source import SourceBlock, SourceDocument, SourceTable
from document.repositories.source_repository import SourceRepo
from infra.identity.client import SESSION_COOKIE_NAME
from main import app
from tests.support.postgres import seed_objective, seed_workspace

pytestmark = pytest.mark.anyio
GRAPH = "/api/v1/workspaces/lab/graph"


@pytest.fixture
async def client(postgres_session_factory, identity_subjects):
    session = await identity_subjects.issue_session(email="owner@example.test")
    await seed_workspace(
        postgres_session_factory,
        "lab",
        user_id=session["user"]["user_id"],
        document_ids=("paper",),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={SESSION_COOKIE_NAME: session["session_id"]},
    ) as client:
        yield client


async def read(client, path=GRAPH, **params):
    response = await client.get(path, params=params)
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200, body
    return body["data"]


async def test_expand_results_and_trace_table_back_to_the_same_section(
    client, postgres_session_factory
):
    await seed_objective(postgres_session_factory, "lab", "power")
    paper = SourceDocument(
        document_id="paper",
        document_order=0,
        title="Laser power",
        text="",
        metadata={"source_fingerprint": "parsed-v1"},
        blocks=(
            SourceBlock(
                "results", "paper", "heading", "Results", 0, heading_path="Results"
            ),
            SourceBlock("p1", "paper", "paragraph", "Lower porosity at 200 W.", 1),
        ),
        tables=(
            SourceTable(
                table_id="table_2",
                document_id="paper",
                table_order=0,
                caption_text="Power and porosity",
                caption_block_id=None,
                page=6,
                heading_path="Results",
                column_headers=("W", "%"),
                table_matrix=(("W", "%"), ("200", "0.3")),
            ),
        ),
    )
    await SourceRepo.replace_document("lab", paper)
    root = await read(client)
    root_id = root["root_node_id"]
    assert root["nodes"] == [
        {"id": root_id, "kind": "workspace", "name": "Research papers", "state": None}
    ]
    assert root["edges"] == []
    assert "source" not in await read(client, f"{GRAPH}/nodes/{root_id}")

    papers = await read(
        client, f"{GRAPH}/nodes/{root_id}/neighbors", node_types="document"
    )
    document = papers["nodes"][1]
    assert document["name"] == "paper.txt"
    contents = await read(
        client, f"{GRAPH}/nodes/{document['id']}/neighbors", direction="out"
    )
    section = contents["nodes"][1]
    assert section["kind"] == "section" and section["name"] == "Results"
    objectives = await read(
        client, f"{GRAPH}/nodes/{root_id}/neighbors", node_types="objective"
    )
    from_objective = await read(
        client, root_node_id=objectives["nodes"][1]["id"], depth=3
    )
    assert section in from_objective["nodes"]
    local = await read(client, root_node_id=section["id"])
    assert {n["kind"] for n in local["nodes"]} == {
        "document",
        "section",
        "paragraph",
        "table",
    }
    assert all(set(n) == {"id", "kind", "name", "state"} for n in local["nodes"])
    paragraph = next(n for n in local["nodes"] if n["kind"] == "paragraph")
    paragraph_detail = await read(client, f"{GRAPH}/nodes/{paragraph['id']}")
    assert paragraph_detail["source"]["source_kind"] == "text_window"
    assert paragraph_detail["source"]["source_ref"] == "p1"

    tables = await read(
        client,
        f"{GRAPH}/nodes/{section['id']}/neighbors",
        edge_types="contains_table",
        direction="out",
    )
    center, table = tables["nodes"]
    assert center == section and table["kind"] == "table"
    table_path = f"{GRAPH}/nodes/{table['id']}"
    parents = await read(client, table_path + "/neighbors", direction="in")
    assert parents["nodes"] == [table, section]
    assert parents["edges"] == tables["edges"]
    edge_id = tables["edges"][0]["id"]
    assert isinstance(edge_id, str) and edge_id
    assert tables["edges"][0] in local["edges"]
    assert len({edge["id"] for edge in local["edges"]}) == len(local["edges"])
    assert parents["edges"][0]["source"] == section["id"]
    assert parents["edges"][0]["target"] == table["id"]
    detail = await read(client, table_path)
    assert detail["relation_counts"] == {"contains_table": 1}
    assert detail["relations"] == {"contains_table": [section]}
    assert detail["source"] == {
        "node_id": table["id"],
        "document_id": "paper",
        "source_kind": "table",
        "source_ref": "table_2",
        "source_version": "parsed-v1",
        "name": "Power and porosity",
        "page": 6,
        "unavailable_reason": None,
    }
    assert "sources" not in detail

    await SourceRepo.replace_document(
        "lab", replace(paper, metadata={"source_fingerprint": "parsed-v2"})
    )
    assert (await client.get(table_path)).json()["data"][
        "code"
    ] == "graph_node_not_found"
    refreshed = await read(client, depth=3)
    new_table = next(n for n in refreshed["nodes"] if n["kind"] == "table")
    assert new_table["id"] != table["id"]


async def test_graph_depth_limits_filters_and_scoped_neighbor_cursor(
    client, postgres_session_factory
):
    objective = await seed_objective(postgres_session_factory, "lab", "power")
    page = await read(client, depth=1, limit=2)
    assert len(page["nodes"]) == 2 and page["truncated"] is True
    center = page["root_node_id"]
    path = f"{GRAPH}/nodes/{center}/neighbors"
    first = await read(client, path, limit=1)
    cursor = first["next_cursor"]
    assert cursor and first["nodes"][1]["kind"] == "document"
    second = await read(client, path, limit=1, cursor=cursor)
    assert second["next_cursor"] is None
    assert second["nodes"][1]["name"] == objective.question
    assert second["nodes"][1]["state"] == objective.confirmation_status
    objective_id = second["nodes"][1]["id"]
    detail = await read(client, f"{GRAPH}/nodes/{objective_id}")
    assert detail["attribute_items"] == [
        {"key": "state", "label": "Status", "value": objective.confirmation_status}
    ]
    assert "source" not in detail
    assert (await read(client, path, direction="in"))["edges"] == []
    for change in (
        {"direction": "out"},
        {"node_types": "document"},
        {"limit": 2},
        {"cursor": "bad"},
    ):
        response = await client.get(
            path, params={"cursor": cursor, "limit": 1, **change}
        )
        assert response.json()["data"]["code"] == "invalid_graph_cursor"

    await seed_workspace(
        postgres_session_factory,
        "lab",
        document_ids=tuple(f"other{i}" for i in range(5)),
    )
    stale = await client.get(path, params={"cursor": cursor, "limit": 1})
    assert stale.json()["data"]["code"] == "invalid_graph_cursor"
    detail = await read(client, f"{GRAPH}/nodes/{center}")
    assert detail["relation_counts"]["contains_document"] == 6
    assert len(detail["relations"]["contains_document"]) == 5


async def test_graph_reads_require_ownership_and_membership(
    client,
    postgres_session_factory,
    identity_subjects,
):
    other = await identity_subjects.issue_session(email="other@example.test")
    await seed_workspace(
        postgres_session_factory,
        "private",
        user_id=other["user"]["user_id"],
        document_ids=("other",),
    )
    private = "/api/v1/workspaces/private/graph"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://lens.test",
        cookies={SESSION_COOKIE_NAME: other["session_id"]},
    ) as other_client:
        foreign = await read(other_client, private, depth=1)
    paper_id = foreign["nodes"][1]["id"]
    for path in (
        private,
        f"{private}/nodes/{paper_id}",
        f"{private}/nodes/{paper_id}/neighbors",
    ):
        assert (await client.get(path)).json()["data"]["code"] == "workspace_not_found"

    for path in (
        f"{GRAPH}?root_node_id={paper_id}",
        f"{GRAPH}/nodes/{paper_id}",
        f"{GRAPH}/nodes/{paper_id}/neighbors",
    ):
        assert (await client.get(path)).json()["data"]["code"] == "graph_node_not_found"


async def test_graph_authentication_and_query_validation_before_storage():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://lens.test"
    ) as client:
        for path in (GRAPH, f"{GRAPH}/nodes/id", f"{GRAPH}/nodes/id/neighbors"):
            assert (await client.get(path)).status_code == 401
        client.cookies.set(SESSION_COOKIE_NAME, "fixture:owner@example.test")
        for path in ("?limit=0", "?depth=4", "/nodes/id/neighbors?direction=sideways"):
            body = (await client.get(GRAPH + path)).json()
            assert body["code"] == 200100 and body["data"]["errors"]
