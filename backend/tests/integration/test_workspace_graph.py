from dataclasses import replace
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from document.domain.source import SourceBlock, SourceDocument, SourceTable
from document.repositories.source_repository import SourceRepo
from infra.identity.client import SESSION_COOKIE_NAME
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM,
    ObjectiveResearchORM,
)
from main import app
from research.domain.comparison_group import ComparisonGroup, ComparisonGroupMember
from research.domain.finding import Finding
from research.domain.objective_experiment_selection import ObjectiveExperimentSelection
from research.domain.paper_experiment import (
    ExperimentComparison,
    ExperimentMeasurementResult,
    ExperimentalVariant,
    ExperimentTestCondition,
    PaperExperimentRevision,
    SourceReference,
)
from research.domain.scientific_fact import ScientificAttribute, ScientificContext
from research.repositories.comparison_group_repository import ComparisonGroupRepo
from research.repositories.experiment_finding_repository import ExperimentFindingRepo
from research.repositories.objective_experiment_selection_repository import (
    ObjectiveExperimentSelectionRepo,
)
from research.repositories.objective_repository import ObjectiveRepo
from research.repositories.paper_experiment_repository import PaperExperimentRepo
from tests.support.postgres import seed_objective, seed_workspace
from workspace.application.graph.projection import node_id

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


@pytest.fixture
def paper():
    return SourceDocument(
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
                table_matrix=(("W", "%"), ("160", "0.8"), ("200", "0.3")),
            ),
        ),
    )


async def test_expand_results_and_trace_table_back_to_the_same_section(
    client, postgres_session_factory, paper
):
    await seed_objective(postgres_session_factory, "lab", "power")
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


@pytest.fixture
async def power_experiment(client, postgres_session_factory, paper):
    await seed_objective(postgres_session_factory, "lab", "power")
    await SourceRepo.replace_document("lab", paper)
    variants = []
    measurements = []
    for power, porosity in ((160, 0.8), (200, 0.3)):
        key = str(power)
        ref = SourceReference(
            "paper", "parsed-v1", "table", "table_2", f"{power} W: {porosity}%"
        )
        variants.append(
            ExperimentalVariant(
                key,
                f"316L at {power} W",
                intervention_attributes=(ScientificAttribute("Power", power, "W"),),
                source_refs=(ref,),
            )
        )
        measurements.append(
            ExperimentMeasurementResult(
                key,
                "porosity",
                key,
                "density",
                porosity,
                "%",
                source_refs=(ref,),
                binding_source_refs=(ref,),
                binding_status="direct",
            )
        )
    comparison = ExperimentComparison(
        "power",
        "160",
        "200",
        "porosity",
        ("160",),
        ("200",),
        status="ready",
        relation_status="direct",
        direction="decrease",
        source_refs=(
            SourceReference(
                "paper", "parsed-v1", "text_window", "p1", "Lower porosity at 200 W."
            ),
        ),
        binding_source_refs=measurements[0].source_refs,
    )
    revision = PaperExperimentRevision(
        "lpbf",
        "paper",
        1,
        "parsed-v1",
        "Laser power series",
        "LPBF 316L",
        binding_status="bound",
        variants=tuple(variants),
        measurements=tuple(measurements),
        test_conditions=(
            ExperimentTestCondition("density", "density", method="Archimedes"),
        ),
        comparisons=(comparison,),
    )
    async with postgres_session_factory() as db, db.begin():
        return await PaperExperimentRepo.add_revision(db, revision)


async def power_analysis(db, version, document_ids=("paper",)):
    now = datetime.now(timezone.utc)
    objective = await db.get(ObjectiveResearchORM, ("lab", "power"))
    objective.payload = {
        **objective.payload,
        "confirmation_status": "confirmed",
        "active_analysis_version": version,
    }
    analysis = ObjectiveAnalysisORM(
        workspace_id="lab",
        objective_id="power",
        analysis_version=version,
        status="succeeded",
        created_at=now,
        updated_at=now,
        payload={
            "workspace_id": "lab",
            "objective_id": "power",
            "analysis_version": version,
            "analysis_contract_version": "research-work-item.v1",
            "phase": "published",
            "document_inputs": [
                {"document_id": doc, "preparation_fingerprint": "parsed-v1"}
                for doc in document_ids
            ],
            "total_document_count": len(document_ids),
        },
    )
    db.add(analysis)
    await db.flush()
    return analysis


async def publish_power_results(session_factory, experiment, version):
    async with session_factory() as db, db.begin():
        analysis = await power_analysis(db, version)
        for rank, (key, statement) in enumerate(
            (
                ("effect", "Lower porosity at 200 W."),
                ("baseline", "160 W gave 0.8% porosity."),
            )
        ):
            selection = ObjectiveExperimentSelection(
                f"{key}-selection-{version}",
                "power",
                version,
                "lpbf",
                1,
                "porosity",
                measurement_keys=("160",) if key == "baseline" else (),
                comparison_keys=("power",) if key == "effect" else (),
            )
            await ObjectiveExperimentSelectionRepo.add_selection(
                db,
                "lab",
                selection,
                revision_id=experiment.revision_id,
            )
            finding = Finding(
                workspace_id="lab",
                objective_id="power",
                analysis_version=version,
                finding_id=f"{key}-{version}",
                statement=statement,
                factors=("power",),
                outcome="porosity",
                direction="decrease" if key == "effect" else "unknown",
                assertion_strength="descriptive",
                attribution_scope="descriptive_only",
                synthesis_status="single_study",
                certainty=0.8,
                display_rank=rank,
                mechanisms=(),
                scientific_context=ScientificContext(
                    material=(ScientificAttribute("Alloy", "316L"),),
                    process=(ScientificAttribute("Layer thickness", 30, "um"),),
                ),
                limitations=("One study" if key == "effect" else "One sample",),
                selection_ids=(selection.selection_id,),
            )
            await ExperimentFindingRepo.add_finding(db, finding)
        await ObjectiveRepo.publish_analysis(db, analysis)


async def test_trace_published_comparison_to_shared_table_and_back(
    client, postgres_session_factory, power_experiment, paper
):
    await publish_power_results(postgres_session_factory, power_experiment, 1)
    async with postgres_session_factory() as db, db.begin():
        await PaperExperimentRepo.add_revision(
            db,
            replace(
                power_experiment.revision,
                experiment_version=2,
                label="Revised experiment",
            ),
        )
    objective = node_id("objective", "power")
    page = await read(client, f"{GRAPH}/nodes/{objective}/neighbors", direction="out")
    assert {e["kind"] for e in page["edges"]} == {"has_finding"}
    assert all(set(n) == {"id", "name", "kind", "state"} for n in page["nodes"])
    effect = next(
        n["id"] for n in page["nodes"] if n["name"] == "Lower porosity at 200 W."
    )
    assert effect == node_id("finding", "effect-1")
    detail = await read(client, f"{GRAPH}/nodes/{effect}")
    assert detail["finding"] == {"objective_id": "power", "finding_id": "effect-1"}
    assert set(detail["node"]) == {"id", "name", "kind", "state"}
    assert {a["value"] for a in detail["attribute_items"]} == {
        "published",
        "316L",
        "30 um",
    }
    assert detail["limitations"] == ["One study"]
    (experiment,) = detail["relations"]["uses_experiment"]
    assert experiment["name"] == "Laser power series"
    local = await read(client, root_node_id=experiment["id"], depth=2)
    assert {n["name"] for n in local["nodes"] if n["kind"] == "parameter"} == {
        "Power · 160 W",
        "Power · 200 W",
    }
    assert any(n["name"] == "Archimedes" for n in local["nodes"])
    comparison = next(n for n in local["nodes"] if n["kind"] == "comparison")
    compared = await read(client, f"{GRAPH}/nodes/{comparison['id']}")
    assert len(compared["relations"]["compares_variant"]) == 2
    measurements = compared["relations"]["compares_measurement"]
    assert {n["name"] for n in measurements} == {"porosity · 0.8%", "porosity · 0.3%"}
    assert {c["source_ref"] for c in compared["sources"]} == {"p1", "table_2"}
    citations = [c for c in detail["sources"] if c["source_kind"] == "table"]
    assert len(citations) == 2
    assert {c["quote"] for c in citations} == {"160 W: 0.8%", "200 W: 0.3%"}
    (table_id,) = {c["node_id"] for c in citations}
    table_path = f"{GRAPH}/nodes/{table_id}"
    table = await read(client, table_path)
    assert table["source"]["page"] == 6 and "quote" not in table["source"]
    assert table["relations"]["contains_table"][0]["name"] == "Results"
    incoming = await read(
        client, table_path + "/neighbors", direction="in", edge_types="supported_by"
    )
    assert {e["source"] for e in incoming["edges"]} == {
        n["id"] for n in (*measurements, comparison)
    }
    assert {e["id"] for e in incoming["edges"]} <= set(detail["evidence_edge_ids"])
    for node in measurements:
        measured = await read(client, f"{GRAPH}/nodes/{node['id']}")
        assert "finding" not in measured and "limitations" not in measured
        (citation,) = measured["sources"]
        assert citation in citations and node["name"].endswith(
            citation["quote"].split()[-1]
        )
    baseline = await read(client, f"{GRAPH}/nodes/{node_id('finding', 'baseline-1')}")
    assert baseline["limitations"] == ["One sample"]
    assert [c["quote"] for c in baseline["sources"]] == ["160 W: 0.8%"]
    shared = [
        e["source"]
        for e in incoming["edges"]
        if e["id"] in baseline["evidence_edge_ids"]
    ]
    assert shared == [
        next(n["id"] for n in measurements if n["name"] == "porosity · 0.8%")
    ]

    await SourceRepo.replace_document("lab", replace(paper, tables=()))
    missing = await read(client, table_path)
    assert missing["source"]["unavailable_reason"] == "source_not_found"
    await SourceRepo.replace_document(
        "lab", replace(paper, metadata={"source_fingerprint": "parsed-v2"})
    )
    old = await read(client, table_path)
    assert old["source"]["unavailable_reason"] == "source_version_changed"
    assert "contains_table" not in old["relations"]
    after = await read(client, f"{GRAPH}/nodes/{effect}")
    assert all(
        c["unavailable_reason"] == "source_version_changed" for c in after["sources"]
    )
    assert after["evidence_edge_ids"] == detail["evidence_edge_ids"]


async def test_graph_expands_only_included_comparison_group_members(
    client, postgres_session_factory
):
    papers = ("paper", "replicate", "validation", "background", "different-alloy")
    await seed_workspace(postgres_session_factory, "lab", document_ids=papers)
    await seed_objective(postgres_session_factory, "lab", "power")
    async with postgres_session_factory() as db, db.begin():
        analysis = await power_analysis(db, 1, papers)
        for doc, porosity in zip(papers, (0.8, 0.9, 0.7, 1.8, 2.1)):
            revision = PaperExperimentRevision(
                doc,
                doc,
                1,
                "parsed-v1",
                f"Trial {doc}",
                "160 W build",
                measurements=(
                    ExperimentMeasurementResult(
                        "porosity",
                        "porosity",
                        None,
                        None,
                        porosity,
                        "%",
                        binding_status="direct",
                    ),
                ),
            )
            stored = await PaperExperimentRepo.add_revision(db, revision)
            selection = ObjectiveExperimentSelection(
                doc,
                "power",
                1,
                doc,
                1,
                "porosity",
                measurement_keys=("porosity",),
            )
            await ObjectiveExperimentSelectionRepo.add_selection(
                db, "lab", selection, revision_id=stored.revision_id
            )
        group = ComparisonGroup(
            "lpbf",
            "power",
            1,
            "porosity",
            "measurement",
            ("316L at 160 W",),
            members=(
                *(
                    ComparisonGroupMember(
                        doc, "included", "comparable", "Matched settings"
                    )
                    for doc in papers[:3]
                ),
                ComparisonGroupMember(
                    "background", "context", "unknown", "Unspecified scan speed"
                ),
                ComparisonGroupMember(
                    "different-alloy", "excluded", "non_comparable", "Other alloy"
                ),
            ),
        )
        await ComparisonGroupRepo.add_group(db, "lab", group)
        finding = Finding(
            workspace_id="lab",
            objective_id="power",
            analysis_version=1,
            finding_id="replicated",
            statement="Porosity below 1% at 160 W",
            factors=("power",),
            outcome="porosity",
            direction="unknown",
            assertion_strength="descriptive",
            attribution_scope="descriptive_only",
            synthesis_status="agreement",
            certainty=0.8,
            display_rank=0,
            mechanisms=(),
            scientific_context=ScientificContext(),
            limitations=(),
            selection_ids=("paper", "replicate"),
            comparison_group_ids=(group.group_id,),
        )
        await ExperimentFindingRepo.add_finding(db, finding)
        await ObjectiveRepo.publish_analysis(db, analysis)
    page = await read(client, root_node_id=node_id("finding", "replicated"), depth=2)
    assert {n["name"] for n in page["nodes"] if n["kind"] == "experiment"} == {
        "Trial paper",
        "Trial replicate",
        "Trial validation",
    }
    assert {n["name"] for n in page["nodes"] if n["kind"] == "measurement"} == {
        "porosity · 0.8%",
        "porosity · 0.9%",
        "porosity · 0.7%",
    }
    assert {e["source"] for e in page["edges"] if e["kind"] == "has_experiment"} == {
        node_id("document", doc) for doc in papers[:3]
    }
    for doc in papers[3:]:
        data = await read(
            client,
            f"{GRAPH}/nodes/{node_id('document', doc)}/neighbors",
            edge_types="has_experiment",
        )
        assert data["edges"] == []


async def test_graph_replaces_published_findings_without_loading_old_nodes(
    client, postgres_session_factory, power_experiment
):
    path = f"{GRAPH}/nodes/{node_id('objective', 'power')}/neighbors"
    assert not (await read(client, path, direction="out"))["edges"]
    await publish_power_results(postgres_session_factory, power_experiment, 1)
    first = await read(client, path, direction="out", limit=1)
    old = first["nodes"][1]["id"]
    async with postgres_session_factory() as db, db.begin():
        failed = await power_analysis(db, 2)
        failed.status = "failed"
        failed.payload = {
            **failed.payload,
            "phase": "failed",
            "error_message": "Analysis failed",
        }
    assert (await read(client, path, direction="out", limit=1)) == first
    await publish_power_results(postgres_session_factory, power_experiment, 3)
    latest = await read(client, path, direction="out")
    assert {n["id"] for n in latest["nodes"][1:]} == {
        node_id("finding", key) for key in ("effect-3", "baseline-3")
    }
    stale = await client.get(
        path, params={"direction": "out", "limit": 1, "cursor": first["next_cursor"]}
    )
    assert stale.json()["data"]["code"] == "invalid_graph_cursor"
    for url in (
        f"{GRAPH}?root_node_id={old}",
        f"{GRAPH}/nodes/{old}",
        f"{GRAPH}/nodes/{old}/neighbors",
    ):
        assert (await client.get(url)).json()["data"]["code"] == "graph_node_not_found"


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
