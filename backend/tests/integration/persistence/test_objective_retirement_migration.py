from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, inspect, select

pytestmark = pytest.mark.parametrize(
    "postgres_sync_engine", ["20261206_0116"], indirect=True
)

BACKEND_ROOT = Path(__file__).resolve().parents[3]
WORKSPACE_ID = "legacy-archive-workspace"
OBJECTIVE_ID = "legacy-archive-objective"
NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def _table(connection, name: str) -> Table:
    return Table(name, MetaData(), autoload_with=connection)


def test_objective_retirement_archives_every_affected_legacy_record(
    postgres_sync_engine,
):
    with postgres_sync_engine.begin() as connection:
        workspaces = _table(connection, "workspaces")
        objectives = _table(connection, "research_objectives")
        analyses = _table(connection, "objective_analyses")
        checkpoints = _table(connection, "objective_analysis_legacy_checkpoints")
        curations = _table(connection, "finding_curation_records")
        feedback = _table(connection, "finding_feedback_records")
        plans = _table(connection, "objective_experiment_plans")
        work_items = _table(connection, "research_work_items")
        work_item_revisions = _table(connection, "research_work_item_revisions")

        connection.execute(
            workspaces.insert().values(
                workspace_id=WORKSPACE_ID,
                owner_user_id="legacy-owner",
                name="Legacy workspace",
                description=None,
                status="idle",
                created_at=NOW,
                updated_at=NOW,
                discovery_ready=False,
                discovery_document_inputs=[],
                discovery_objective_ids=[],
                discovery_study_dispositions=[],
                discovery_updated_at=None,
            )
        )
        connection.execute(
            objectives.insert().values(
                workspace_id=WORKSPACE_ID,
                objective_id=OBJECTIVE_ID,
                rank=1,
                origin="system_discovered",
                payload={
                    "question": "How does scan strategy affect stress?",
                    "variables": ["scan strategy"],
                    "outcomes": ["residual stress"],
                    "active_analysis_version": 2,
                    "published_analysis_version": 2,
                    "parent_objective_id": "removed-parent",
                    "parent_analysis_version": 9,
                    "derivation_basis": [{"kind": "finding", "reference_id": "missing"}],
                },
                created_at=NOW,
                updated_at=NOW,
            )
        )
        connection.execute(
            analyses.insert(),
            [
                {
                    "workspace_id": WORKSPACE_ID,
                    "objective_id": OBJECTIVE_ID,
                    "analysis_version": 1,
                    "status": "succeeded",
                    "payload": {
                        "scientific_record_source": "experiment_graph",
                        "evidence_records": [{"evidence_id": "graph-evidence"}],
                        "paper_contributions": [{"document_id": "doc-1"}],
                        "findings": [{"finding_id": "graph-finding"}],
                    },
                    "created_at": NOW,
                    "updated_at": NOW,
                },
                {
                    "workspace_id": WORKSPACE_ID,
                    "objective_id": OBJECTIVE_ID,
                    "analysis_version": 2,
                    "status": "succeeded",
                    "payload": {
                        "scientific_record_source": "legacy_snapshot",
                        "origin": "system_generated",
                        "evidence_records": [{
                            "evidence_id": "legacy-evidence",
                            "source_excerpt": "The scan strategy changed the stress distribution.",
                        }],
                        "paper_contributions": [{"document_id": "doc-1"}],
                        "findings": [{
                            "finding_id": "legacy-finding",
                            "statement": "The stress distribution varied between strategies.",
                        }],
                    },
                    "created_at": NOW,
                    "updated_at": NOW,
                },
            ],
        )
        connection.execute(
            checkpoints.insert().values(
                workspace_id=WORKSPACE_ID,
                objective_id=OBJECTIVE_ID,
                analysis_version=2,
                legacy_key="doc-1:legacy-fingerprint",
                document_id="doc-1",
                input_fingerprint="legacy-fingerprint",
                checkpoint_status="succeeded",
                payload_hash="a" * 64,
                classification="manual_review_required",
                reason="Historical source binding requires review.",
                created_at=NOW,
            )
        )
        connection.execute(
            curations.insert().values(
                curation_id="curation-1",
                workspace_id=WORKSPACE_ID,
                objective_id=OBJECTIVE_ID,
                analysis_version=2,
                finding_id="legacy-finding",
                curated_status="accepted",
                curated_finding={"statement": "Keep the historical statement."},
                note="Reviewed before retirement.",
                reviewer="researcher-1",
                updated_at=NOW,
            )
        )
        connection.execute(
            feedback.insert().values(
                feedback_id="feedback-1",
                workspace_id=WORKSPACE_ID,
                objective_id=OBJECTIVE_ID,
                analysis_version=2,
                finding_id="legacy-finding",
                review_status="open",
                issue_type="missing_context",
                note="Methods remain incomplete.",
                reviewer="researcher-1",
                created_at=NOW,
            )
        )
        connection.execute(
            plans.insert().values(
                plan_id="plan-1",
                workspace_id=WORKSPACE_ID,
                objective_id=OBJECTIVE_ID,
                title="Follow-up scan strategy experiment",
                content="Compare two scan strategies.",
                status="ready_for_review",
                source_message_id=None,
                source_links=[{"kind": "document", "document_id": "doc-1"}, {"kind": "evidence", "id": "legacy-evidence"}],
                metadata_json={"review_gate": {"status": "ready"}, "source_findings": ["legacy-finding"]},
                structured_plan={
                    "variables": [{"name": "scan strategy", "basis": "literature_derived", "basis_evidence_ids": ["legacy-evidence"]}]
                },
                created_by=None,
                updated_by=None,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        connection.execute(
            work_items.insert().values(
                work_item_id="work-item-1",
                workspace_id=WORKSPACE_ID,
                kind="objective_research",
                title="Legacy research",
                status="blocked",
                current_stage="validating_evidence",
                objective_id=OBJECTIVE_ID,
                parent_work_item_id=None,
                document_ids=["doc-1"],
                input_revision_ids=["legacy-evidence"],
                output_revision_ids=["legacy-evidence"],
                requires_user_confirmation=False,
                blocked_reason="research_evidence_insufficient",
                revision=3,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        connection.execute(
            work_item_revisions.insert().values(
                work_item_id="work-item-1",
                stage="validating_evidence",
                revision_kind="objective_evidence",
                revision_id="legacy-evidence",
                role="output",
                created_at=NOW,
            )
        )

        config = Config(str(BACKEND_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "20261207_0117")

        archive = _table(connection, "objective_legacy_archive")
        records = connection.execute(
            select(archive).where(
                archive.c.workspace_id == WORKSPACE_ID,
                archive.c.objective_id == OBJECTIVE_ID,
            )
        ).mappings().all()
        by_kind = {(row["record_kind"], row["record_key"]): row for row in records}

        assert {kind for kind, _ in by_kind} >= {
            "objective",
            "objective_analysis",
            "objective_checkpoint",
            "finding_curation",
            "finding_feedback",
            "experiment_plan",
            "work_item",
            "work_item_revision",
        }
        assert by_kind[("objective_analysis", "2")]["record_payload"]["payload"][
            "evidence_records"
        ][0]["evidence_id"] == "legacy-evidence"
        assert by_kind[("objective_checkpoint", "1")]["record_payload"][
            "legacy_key"
        ] == "doc-1:legacy-fingerprint"
        assert by_kind[("finding_curation", "curation-1")]["record_payload"][
            "curated_finding"
        ]["statement"] == "Keep the historical statement."
        assert by_kind[("experiment_plan", "plan-1")]["record_payload"][
            "metadata_json"
        ]["review_gate"]["status"] == "ready"
        assert len(by_kind[("objective_analysis", "2")]["payload_digest"]) == 64

        current_v1 = connection.execute(
            select(analyses).where(
                analyses.c.analysis_version == 1,
                analyses.c.objective_id == OBJECTIVE_ID,
            )
        ).mappings().one()
        current_v2 = connection.execute(
            select(analyses).where(
                analyses.c.analysis_version == 2,
                analyses.c.objective_id == OBJECTIVE_ID,
            )
        ).mappings().one()
        assert current_v1["payload"]["scientific_record_source"] == "experiment_graph"
        assert "evidence_records" not in current_v1["payload"]
        assert current_v2["payload"]["scientific_record_source"] == "legacy_snapshot"
        assert connection.execute(
            select(objectives.c.payload).where(objectives.c.objective_id == OBJECTIVE_ID)
        ).scalar_one()["active_analysis_version"] == 2
        assert not inspect(connection).has_table("objective_analysis_legacy_checkpoints")
        assert not inspect(connection).has_table("finding_curation_records")
        assert not inspect(connection).has_table("finding_feedback_records")

        current_work_item = connection.execute(
            select(work_items).where(work_items.c.work_item_id == "work-item-1")
        ).mappings().one()
        assert current_work_item["current_stage"] == "reconstructing_experiments"
        assert current_work_item["status"] == "active"
        assert current_work_item["blocked_reason"] is None
        assert current_work_item["output_revision_ids"] == []
        assert connection.execute(select(work_item_revisions)).all() == []
        current_plan = connection.execute(
            select(plans).where(plans.c.plan_id == "plan-1")
        ).mappings().one()
        assert current_plan["source_links"] == [{"kind": "document", "document_id": "doc-1"}]
        assert current_plan["metadata_json"] == {}
        assert current_plan["status"] == "draft"
