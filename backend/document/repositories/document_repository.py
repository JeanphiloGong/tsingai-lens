"""Document identity and preparation repository."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from document.domain import Document, SourceDocument
from document.repositories.source_repository import SourceRepository
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.postgres.models.workspace import (
    DocumentORM,
    DocumentPreparationORM,
)


class DocumentNotFound(FileNotFoundError):
    """The Document is absent or outside the requested Workspace."""


@dataclass(frozen=True)
class DocumentPreparationState:
    status: str
    preparation_fingerprint: str | None
    current_stage: str | None = None
    progress_percent: int = 0
    progress_detail: Mapping[str, Any] | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    input_fingerprint: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.progress_detail is None:
            object.__setattr__(self, "progress_detail", {})


class DocumentRepository:
    def __init__(self, source_repository: SourceRepository | None = None) -> None:
        self.sources = source_repository or SourceRepository()

    async def read_preparation(
        self,
        workspace_id: str,
        document_id: str,
        *,
        db: AsyncSession | None = None,
        for_update: bool = False,
    ) -> DocumentPreparationState:
        if for_update and db is None:
            raise ValueError("A preparation lock needs the receiving transaction")
        context = AsyncSessionLocal() if db is None else nullcontext(db)
        async with context as session:
            row = await session.scalar(
                select(DocumentORM).where(
                    DocumentORM.document_id == document_id,
                    DocumentORM.workspace_id == workspace_id,
                )
            )
            if row is None:
                raise DocumentNotFound(document_id)
            preparation = await session.get(
                DocumentPreparationORM,
                document_id,
                options=(
                    defer(DocumentPreparationORM.artifact_json),
                    defer(DocumentPreparationORM.paper_map_payload),
                ),
                with_for_update=for_update,
                populate_existing=for_update,
            )
            return DocumentPreparationState(
                status=preparation.status if preparation is not None else row.status,
                preparation_fingerprint=(
                    (
                        preparation.preparation_fingerprint
                        or dict(preparation.profile_json or {}).get("profile_fingerprint")
                        or preparation.source_fingerprint
                    )
                    if preparation is not None
                    else None
                ),
                current_stage=preparation.current_stage if preparation is not None else None,
                progress_percent=preparation.progress_percent if preparation is not None else 0,
                progress_detail=dict(preparation.progress_detail or {}) if preparation is not None else {},
                errors=tuple(preparation.errors or ()) if preparation is not None else (),
                warnings=tuple(preparation.warnings or ()) if preparation is not None else (),
                input_fingerprint=preparation.input_fingerprint if preparation is not None else None,
                started_at=preparation.started_at if preparation is not None else None,
                finished_at=preparation.finished_at if preparation is not None else None,
            )

    async def start_preparation(
        self,
        *,
        workspace_id: str,
        document_id: str,
        input_fingerprint: str,
    ) -> DocumentPreparationState:
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db, db.begin():
            document = await db.scalar(
                select(DocumentORM).where(
                    DocumentORM.document_id == document_id,
                    DocumentORM.workspace_id == workspace_id,
                )
            )
            if document is None:
                raise DocumentNotFound(document_id)
            row = await db.get(DocumentPreparationORM, document_id, with_for_update=True)
            if row is None:
                row = DocumentPreparationORM(
                    document_id=document_id,
                    status="processing",
                    current_stage="source_parsing",
                    progress_percent=0,
                    progress_detail={},
                    errors=[],
                    warnings=[],
                    input_fingerprint=input_fingerprint,
                    preparation_fingerprint=None,
                    started_at=now,
                    updated_at=now,
                    created_at=now,
                )
                db.add(row)
            else:
                row.status = "processing"
                row.current_stage = "source_parsing"
                row.progress_percent = 0
                row.progress_detail = {}
                row.errors = []
                row.warnings = []
                row.input_fingerprint = input_fingerprint
                row.preparation_fingerprint = None
                row.started_at = now
                row.finished_at = None
                row.updated_at = now
            await db.flush()
            return _preparation_from_row(row)

    async def update_preparation(
        self,
        *,
        workspace_id: str,
        document_id: str,
        status: str | None = None,
        current_stage: str | None = None,
        progress_percent: int | None = None,
        progress_detail: Mapping[str, Any] | None = None,
        errors: tuple[str, ...] | None = None,
        warnings: tuple[str, ...] | None = None,
        finished: bool = False,
        preparation_fingerprint: str | None = None,
        source_fingerprint: str | None = None,
        profile_fingerprint: str | None = None,
        parser_version: str | None = None,
        document_analysis_version: str | None = None,
        db: AsyncSession | None = None,
    ) -> DocumentPreparationState:
        context = AsyncSessionLocal() if db is None else nullcontext(db)
        async with context as session:
            row = await session.scalar(
                select(DocumentPreparationORM)
                .join(DocumentORM, DocumentORM.document_id == DocumentPreparationORM.document_id)
                .where(
                    DocumentPreparationORM.document_id == document_id,
                    DocumentORM.workspace_id == workspace_id,
                )
                .with_for_update()
            )
            if row is None:
                raise DocumentNotFound(document_id)
            if status is not None:
                row.status = status
            if current_stage is not None:
                row.current_stage = current_stage
            if progress_percent is not None:
                row.progress_percent = max(0, min(100, progress_percent))
            if progress_detail is not None:
                row.progress_detail = dict(progress_detail)
            if errors is not None:
                row.errors = list(errors)
            if warnings is not None:
                row.warnings = list(warnings)
            if preparation_fingerprint is not None:
                row.preparation_fingerprint = preparation_fingerprint
            if source_fingerprint is not None:
                row.source_fingerprint = source_fingerprint
            if parser_version is not None:
                row.parser_version = parser_version
            if profile_fingerprint is not None or document_analysis_version is not None:
                profile = dict(row.profile_json or {})
                if profile_fingerprint is not None:
                    profile["profile_fingerprint"] = profile_fingerprint
                if document_analysis_version is not None:
                    profile["profile_version"] = document_analysis_version
                row.profile_json = profile
            if finished:
                row.finished_at = datetime.now(timezone.utc)
            row.updated_at = datetime.now(timezone.utc)
            await session.flush()
            return _preparation_from_row(row)

    async def read(
        self,
        *,
        workspace_id: str,
        document_id: str,
        source_version: str | None = None,
        db: AsyncSession | None = None,
    ) -> SourceDocument:
        context = AsyncSessionLocal() if db is None else nullcontext(db)
        async with context as session:
            document = await session.scalar(
                select(DocumentORM).where(
                    DocumentORM.document_id == document_id,
                    DocumentORM.workspace_id == workspace_id,
                )
            )
            if document is None:
                raise DocumentNotFound(document_id)
            preparation = await session.get(DocumentPreparationORM, document_id)
            if preparation is None or not preparation.artifact_json:
                raise FileNotFoundError("document_sources_not_ready")
            current_version = preparation.source_fingerprint
            if source_version is not None and source_version != current_version:
                raise ValueError("source_version_changed")
            source = await self.sources.read_document_in_session(
                workspace_id,
                document_id,
                db=session,
            )
            if source is None:
                raise FileNotFoundError("document_sources_not_ready")
            return source

    async def read_document(
        self,
        *,
        workspace_id: str,
        document_id: str,
        db: AsyncSession | None = None,
    ) -> Document:
        context = AsyncSessionLocal() if db is None else nullcontext(db)
        async with context as session:
            row = await session.scalar(
                select(DocumentORM).where(
                    DocumentORM.document_id == document_id,
                    DocumentORM.workspace_id == workspace_id,
                )
            )
            if row is None:
                raise DocumentNotFound(document_id)
            return Document(
                document_id=row.document_id,
                filename=row.filename,
                sha256=row.sha256,
                media_type=row.media_type,
                size_bytes=row.size_bytes,
            )

    async def list(
        self,
        *,
        workspace_id: str,
        document_ids: tuple[str, ...] | None,
    ) -> tuple[SourceDocument, ...]:
        return await self.sources.list(
            workspace_id=workspace_id,
            document_ids=document_ids,
        )


DocumentRepo = DocumentRepository()


def _preparation_from_row(row: DocumentPreparationORM) -> DocumentPreparationState:
    profile = dict(row.profile_json or {})
    return DocumentPreparationState(
        status=row.status,
        preparation_fingerprint=(
            row.preparation_fingerprint
            or profile.get("profile_fingerprint")
            or row.source_fingerprint
        ),
        current_stage=row.current_stage,
        progress_percent=row.progress_percent,
        progress_detail=dict(row.progress_detail or {}),
        errors=tuple(row.errors or ()),
        warnings=tuple(row.warnings or ()),
        input_fingerprint=row.input_fingerprint,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )

__all__ = [
    "DocumentNotFound",
    "DocumentPreparationState",
    "DocumentRepository",
    "DocumentRepo",
]
