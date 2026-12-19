"""An archived publication can start a new reading without changing old facts."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
import json

import pytest
from sqlalchemy import event, func, select

from exceptions import ResourceConflictException, ResourceNotFoundException
from infra.persistence.postgres.models.objective import (
    ObjectiveAnalysisORM, ObjectiveLegacyArchiveORM, ObjectiveResearchORM,
)
from infra.persistence.postgres.models.workspace import DocumentPreparationORM
from infra.persistence.postgres.models.work_item import WorkItemORM
from research.application.results.experiment_query_service import export_analysis_json
from research.repositories.objective_repository import ObjectiveRepo
from scripts.migrate_legacy_research import (
    MigrationBlocked, apply_migration, deterministic_work_item_id, inspect_migration,
)
from tests.support.postgres import seed_objective, seed_workspace

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 7, tzinfo=UTC)


def _archive(version, *, status="succeeded", document="paper"):
    row = dict(workspace_id="lab", objective_id="stress", analysis_version=version,
               status=status, payload=dict(
                   scientific_record_source="legacy_snapshot", collection_id="lab",
                   objective_id="stress", analysis_version=version, status=status,
                   phase="completed", document_inputs=[dict(document_id=document,
                                                            preparation_fingerprint="frozen")],
                   evidence_records=[{"source_excerpt": "No reported uncertainty."}],
               ))
    encoded = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return ObjectiveLegacyArchiveORM(
        workspace_id="lab", objective_id="stress", source_table="objective_analyses",
        record_kind="objective_analysis", record_key=str(version), record_payload=row,
        payload_digest=sha256(encoded.encode()).hexdigest(), archive_reason="retirement",
        source_migration_revision="20261207_0117", archived_at=NOW,
    )


@pytest.fixture
async def historical(postgres_session_factory):
    factory = postgres_session_factory
    await seed_workspace(factory, "lab", document_ids=("paper",))
    await seed_objective(factory, "lab", "stress")
    async with factory.begin() as db:
        obj = await db.get(ObjectiveResearchORM, ("lab", "stress"))
        obj.payload = dict(obj.payload, confirmation_status="confirmed", active_analysis_version=10,
                           published_analysis_version=10)
        db.add(DocumentPreparationORM(
            document_id="paper", status="ready", source_fingerprint="frozen",
            artifact_json={"document": {"document_id": "paper"}}, created_at=NOW, updated_at=NOW,
        ))
        db.add_all([_archive(2), _archive(10)])
    return factory


async def test_archive_only_numeric_latest_dry_run_and_concurrent_continuation(historical):
    async with historical() as db:
        report = await inspect_migration(db, "lab", "stress")
        assert report.can_apply and report.archive_only and report.analysis_version == 10
        assert report.document_ids == ["paper"]
        assert not db.new and not db.dirty
        assert await db.scalar(select(func.count()).select_from(WorkItemORM)) == 0
    exported = await export_analysis_json("lab", "stress", 10, user_id="user-1")
    assert exported["archive_digest"] == report.archive_digest
    assert exported["legacy_evidence"][0]["source_excerpt"] == "No reported uncertainty."
    with pytest.raises(ResourceNotFoundException):
        await export_analysis_json("lab", "stress", 10, user_id="someone-else")

    async def resume():
        async with historical() as db:
            return await apply_migration(db, "lab", "stress")

    reports = [*await asyncio.gather(resume(), resume()), await resume()]
    assert all(r.applied for r in reports)
    assert sum(bool(r.created_work_item_id) for r in reports) == 1
    async with historical() as db:
        item = (await db.scalars(select(WorkItemORM))).one()
        assert item.work_item_id == deterministic_work_item_id("lab", "stress")
        assert (item.revision, item.current_stage, item.input_revision_ids, item.output_revision_ids) == (
            0, "defining_scope", [], [],
        )
        assert await db.scalar(select(func.count()).select_from(ObjectiveAnalysisORM)) == 0
        assert (await db.get(ObjectiveResearchORM, ("lab", "stress"))).payload["published_analysis_version"] == 10


@pytest.mark.parametrize("problem", ["digest", "identity", "missing", "stale", "failed", "conflict", "other_item"])
async def test_ambiguous_continuation_never_writes(historical, problem):
    async with historical.begin() as db:
        entry = await db.scalar(select(ObjectiveLegacyArchiveORM).where(ObjectiveLegacyArchiveORM.record_key == "10"))
        if problem == "digest":
            entry.payload_digest = "0" * 64
        elif problem == "identity":
            entry.record_key = "11"
        elif problem == "missing":
            await db.delete(await db.get(DocumentPreparationORM, "paper"))
        elif problem == "stale":
            (await db.get(DocumentPreparationORM, "paper")).preparation_fingerprint = "changed"
        elif problem == "failed":
            await db.delete(entry)
            await db.flush()
            db.add(_archive(10, status="failed"))
        elif problem == "conflict":
            db.add(ObjectiveAnalysisORM(workspace_id="lab", objective_id="stress", analysis_version=10,
                                        status="succeeded", payload={"scientific_record_source": "experiment_graph"},
                                        created_at=NOW, updated_at=NOW))
        else:
            db.add(WorkItemORM(work_item_id="unrelated", workspace_id="lab", objective_id="stress",
                               title="Review", kind="objective_research", current_stage="defining_scope",
                               status="active", document_ids=["paper"]))
    async with historical() as db:
        with pytest.raises(MigrationBlocked):
            await apply_migration(db, "lab", "stress")
        assert await db.get(WorkItemORM, deterministic_work_item_id("lab", "stress")) is None
    if problem == "stale":
        async with historical() as db:
            result = await apply_migration(db, "lab", "stress", reread_changed_sources=True)
            assert result.applied and result.historical_fingerprint_matches == {"paper": False}
    if problem in {"digest", "identity", "failed"}:
        with pytest.raises((ResourceConflictException, ResourceNotFoundException)):
            await export_analysis_json("lab", "stress", 10, user_id="user-1")
    if problem == "conflict":
        assert await ObjectiveRepo.read_legacy_analysis("lab", "stress", 10) is None


async def test_failure_after_insert_rolls_back_work_item(historical):
    async with historical() as db:
        @event.listens_for(db.sync_session, "after_flush")
        def fail_after_insert(session, context):
            raise RuntimeError("simulated report failure")

        with pytest.raises(RuntimeError, match="simulated report failure"):
            await apply_migration(db, "lab", "stress")
    async with historical() as db:
        assert await db.scalar(select(func.count()).select_from(WorkItemORM)) == 0
