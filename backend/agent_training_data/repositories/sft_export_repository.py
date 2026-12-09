from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from infra.persistence.postgres.models.training_data import SftExportRunORM


class SftExportRepository:
    async def create(
        self,
        db: AsyncSession,
        *,
        export_id: str,
        filters: dict,
        candidate_ids: list[str],
        dataset_contract: str,
        mode: str,
        now: datetime,
    ) -> SftExportRunORM:
        export = SftExportRunORM(
            export_id=export_id,
            filters=filters,
            candidate_ids=candidate_ids,
            dataset_contract=dataset_contract,
            mode=mode,
            status="running",
            row_count=0,
            created_at=now,
        )
        db.add(export)
        await db.flush()
        return export

    async def read(self, db: AsyncSession, *, export_id: str) -> SftExportRunORM | None:
        return await db.scalar(
            select(SftExportRunORM).where(SftExportRunORM.export_id == export_id)
        )

    async def complete(
        self,
        db: AsyncSession,
        *,
        export: SftExportRunORM,
        row_count: int,
        digest: str,
        artifact_key: str | None,
        completed_at: datetime,
    ) -> None:
        export.status = "completed"
        export.row_count = row_count
        export.digest = digest
        export.artifact_key = artifact_key
        export.completed_at = completed_at

    def fail(self, export: SftExportRunORM, *, error: str, completed_at: datetime) -> None:
        export.status = "failed"
        export.error = error
        export.completed_at = completed_at


sft_export_repository = SftExportRepository()
