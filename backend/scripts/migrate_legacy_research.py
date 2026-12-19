"""Resume a confirmed historical Objective from its verified document scope.

Dry-run by default. The only write is a fresh Work Item. The normal first
stage must reread each paper and reconstruct its experiments. Historical
receipts, publications and scientific records are never changed here.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from exceptions import ResourceConflictException  # noqa: E402
from infra.persistence.database import (  # noqa: E402
    AsyncSessionLocal, DatabaseSettings, build_database_engine,
)
from infra.persistence.postgres.models.objective import (  # noqa: E402
    ObjectiveAnalysisORM, ObjectiveLegacyArchiveORM, ObjectiveResearchORM,
    ObjectiveExperimentSelectionORM,
)
from infra.persistence.postgres.models.workspace import (  # noqa: E402
    DocumentORM, DocumentPreparationORM, WorkspaceORM,
)
from infra.persistence.postgres.models.work_item import WorkItemORM  # noqa: E402
from research.repositories.objective_repository import checked_archive_analysis  # noqa: E402


@dataclass
class LegacyResearchMigrationReport:
    workspace_id: str
    objective_id: str
    mode: str
    deterministic_work_item_id: str
    analysis_version: int | None = None
    analysis_status: str | None = None
    published_analysis_version: int | None = None
    archive_digest: str | None = None
    archive_only: bool = False
    document_ids: list[str] = field(default_factory=list)
    historical_fingerprint_matches: dict[str, bool] = field(default_factory=dict)
    preparation_statuses: dict[str, str] = field(default_factory=dict)
    existing_work_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked_reasons: list[str] = field(default_factory=list)
    created_work_item_id: str | None = None
    applied: bool = False

    @property
    def can_apply(self) -> bool:
        return not self.blocked_reasons


class MigrationBlocked(RuntimeError):
    def __init__(self, report: LegacyResearchMigrationReport):
        self.report = report
        super().__init__(", ".join(report.blocked_reasons))


def deterministic_work_item_id(workspace_id: str, objective_id: str) -> str:
    digest = sha256(f"legacy-objective-v5:{workspace_id}:{objective_id}".encode()).hexdigest()
    return f"research_legacy_{digest[:32]}"


async def inspect_migration(
    db: AsyncSession, workspace_id: str, objective_id: str, *,
    mode: str = "dry-run", reread_changed_sources: bool = False,
) -> LegacyResearchMigrationReport:
    report = LegacyResearchMigrationReport(
        workspace_id, objective_id, mode, deterministic_work_item_id(workspace_id, objective_id)
    )
    lock = mode == "apply"
    # Serialize competing continuations before inspecting the selected version
    # or any Work Item. A fresh read after the lock sees a previous commit.
    if await db.get(WorkspaceORM, workspace_id, with_for_update=lock) is None:
        report.blocked_reasons.append("workspace_not_found")
        return report
    objective = await db.get(
        ObjectiveResearchORM, (workspace_id, objective_id), with_for_update=lock, populate_existing=True
    )
    if objective is None:
        report.blocked_reasons.append("objective_not_found")
        return report
    scope = objective.payload
    if scope.get("confirmation_status") != "confirmed" or not scope.get("question"):
        report.blocked_reasons.append("objective_not_confirmed")
    report.published_analysis_version = scope.get("published_analysis_version")
    archive = ObjectiveLegacyArchiveORM
    archives = (await db.scalars(select(archive).where(
        archive.workspace_id == workspace_id, archive.objective_id == objective_id,
        archive.record_kind == "objective_analysis",
    ))).all()
    try:
        snapshots = {entry.analysis_version: entry for entry in map(checked_archive_analysis, archives)}
    except ResourceConflictException:
        report.blocked_reasons.append("analysis_archive_invalid")
        return report
    if not snapshots:
        report.blocked_reasons.append("legacy_archive_not_found")
        return report
    model = ObjectiveAnalysisORM
    latest = await db.scalar(select(model).where(
        model.workspace_id == workspace_id, model.objective_id == objective_id,
    ).order_by(model.analysis_version.desc()).limit(1))
    version = max(max(snapshots), latest.analysis_version if latest else 0)
    report.analysis_version = version
    if scope.get("active_analysis_version") != version:
        report.blocked_reasons.append("active_analysis_version_conflict")
    snapshot = snapshots.get(version)
    if snapshot is None:
        report.blocked_reasons.append("active_analysis_not_archived")
        return report
    report.archive_digest = snapshot.archive_digest
    report.analysis_status = snapshot.status
    report.archive_only = latest is None or latest.analysis_version < version
    if not report.archive_only and (latest.status != snapshot.status or latest.payload != snapshot.payload):
        report.blocked_reasons.append("current_analysis_archive_conflict")
    if snapshot.status != "succeeded":
        report.blocked_reasons.append("analysis_not_succeeded")
    selection = ObjectiveExperimentSelectionORM
    if snapshot.payload.get("scientific_record_source") != "legacy_snapshot" or await db.scalar(
        select(selection.id).where(
            selection.workspace_id == workspace_id, selection.objective_id == objective_id,
            selection.analysis_version == version,
        ).limit(1)
    ) is not None:
        report.blocked_reasons.append("analysis_not_legacy_snapshot")
    published = report.published_analysis_version
    if published is not None:
        publication = await db.get(model, (workspace_id, objective_id, published))
        if published > version or not (
            publication.status == "succeeded" if publication is not None else
            published in snapshots and snapshots[published].status == "succeeded"
            and snapshots[published].payload.get("scientific_record_source") == "legacy_snapshot"
        ):
            report.blocked_reasons.append("publication_unavailable")
    inputs = snapshot.payload.get("document_inputs")
    expected = {}
    if not isinstance(inputs, list) or not inputs:
        report.blocked_reasons.append("analysis_has_no_document_inputs")
        return report
    for entry in inputs:
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(key), str) and entry[key].strip()
            for key in ("document_id", "preparation_fingerprint")
        ):
            report.blocked_reasons.append("invalid_document_input")
            return report
        doc = entry["document_id"]
        if doc in expected or doc in (scope.get("excluded_document_ids") or ()):
            report.blocked_reasons.append("ambiguous_document_scope")
            return report
        expected[doc] = entry["preparation_fingerprint"]
    report.document_ids = list(expected)
    prep = DocumentPreparationORM
    query = select(prep).join(DocumentORM).where(
        DocumentORM.workspace_id == workspace_id, DocumentORM.document_id.in_(expected),
    ).options(load_only(prep.status, prep.preparation_fingerprint, prep.source_fingerprint,
                        prep.profile_json, prep.artifact_json)).order_by(prep.document_id)
    if lock:
        query = query.with_for_update()
    preparations = {row.document_id: row for row in await db.scalars(query)}
    for doc, fingerprint in expected.items():
        row = preparations.get(doc)
        report.preparation_statuses[doc] = row.status if row else "missing"
        if row is None or row.status != "ready":
            report.blocked_reasons.append(f"preparation_not_ready:{doc}")
            continue
        artifact = (row.artifact_json or {}).get("document") or {}
        if (not row.source_fingerprint or artifact.get("document_id") != doc or
                (artifact.get("metadata") or {}).get("source_fingerprint", row.source_fingerprint)
                != row.source_fingerprint):
            report.blocked_reasons.append(f"source_identity_invalid:{doc}")
            continue
        current = (row.preparation_fingerprint or (row.profile_json or {}).get("profile_fingerprint")
                   or row.source_fingerprint)
        report.historical_fingerprint_matches[doc] = current == fingerprint
    if False in report.historical_fingerprint_matches.values():
        report.warnings.append("Current preparations differ. Reconstruct from current sources.")
        if not reread_changed_sources:
            report.blocked_reasons.append("changed_sources_require_review")
    existing = (await db.scalars(select(WorkItemORM).where(
        (WorkItemORM.work_item_id == report.deterministic_work_item_id) |
        ((WorkItemORM.workspace_id == workspace_id) & (WorkItemORM.objective_id == objective_id)
         & (WorkItemORM.kind == "objective_research"))
    ))).all()
    report.existing_work_item_ids = sorted(item.work_item_id for item in existing)
    if existing and (len(existing) != 1 or existing[0].work_item_id != report.deterministic_work_item_id
                     or existing[0].workspace_id != workspace_id or existing[0].objective_id != objective_id
                     or existing[0].kind != "objective_research" or existing[0].document_ids != report.document_ids):
        report.blocked_reasons.append("work_item_scope_conflict")
    return report


async def apply_migration(
    db: AsyncSession, workspace_id: str, objective_id: str, *, reread_changed_sources: bool = False,
) -> LegacyResearchMigrationReport:
    async with db.begin():
        report = await inspect_migration(db, workspace_id, objective_id, mode="apply",
                                         reread_changed_sources=reread_changed_sources)
        if not report.can_apply:
            raise MigrationBlocked(report)
        if not report.existing_work_item_ids:
            objective = await db.get(ObjectiveResearchORM, (workspace_id, objective_id))
            db.add(WorkItemORM(
                work_item_id=report.deterministic_work_item_id, workspace_id=workspace_id,
                title=objective.payload["question"], kind="objective_research", status="active",
                current_stage="defining_scope", objective_id=objective_id, document_ids=report.document_ids,
                input_revision_ids=[], output_revision_ids=[], requires_user_confirmation=False, revision=0,
            ))
            await db.flush()
            report.created_work_item_id = report.deterministic_work_item_id
        report.applied = True
    return report


async def _main(args) -> int:
    engine = build_database_engine(DatabaseSettings())
    AsyncSessionLocal.configure(bind=engine)
    try:
        async with AsyncSessionLocal() as db:
            try:
                action = apply_migration if args.apply else inspect_migration
                report = await action(db, args.workspace_id, args.objective_id,
                                      reread_changed_sources=args.reread_changed_sources)
            except MigrationBlocked as exc:
                report = exc.report
        print(json.dumps(dict(asdict(report), can_apply=report.can_apply), sort_keys=True, indent=2),
              file=args.report or sys.stdout)
        return 0 if report.can_apply else 2
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--objective-id", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--reread-changed-sources", action="store_true",
                        help="Accept a fresh reading of changed inputs after reviewing the report")
    parser.add_argument("--report", type=Path)
    arguments = parser.parse_args()
    if arguments.report:
        arguments.report = os.fdopen(os.open(arguments.report, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w")
    try:
        raise SystemExit(asyncio.run(_main(arguments)))
    finally:
        if arguments.report:
            arguments.report.close()
