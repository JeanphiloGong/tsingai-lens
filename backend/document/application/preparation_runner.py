"""Prepare one document for later workspace-level research work."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256 as hash_sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Awaitable, Callable

import httpx
import pandas as pd
from openai import OpenAI
from document.application import profile_service as document_profile_service
from document.application.profile_extraction import (
    DOCUMENT_PROFILE_PROMPT_VERSION,
    DocumentProfileExtractor,
)
from workspace.application import workspace_service
from document.application import references as source_reference_extraction_service
from document.domain.source import SourceDocument
from document.domain.document import Document
from exceptions import ServiceUnavailableException
from infra.llm.model_credentials import provider_options
from infra.persistence.database import AsyncSessionLocal
from infra.persistence.file import FileWorkspace, object_store, workspace_files
from infra.source.build_source_artifacts import build_source_artifacts
from infra.source.artifact_bundle import SourceArtifactBundle
from infra.source.config.source_parser_config import (
    InputConfig,
    InputStorageConfig,
    SourceParserConfig,
    StorageConfig,
)
from workspace.repositories.workspace_repository import StoredDocument
from model_connections.repositories.model_connection_repository import ModelConnectionRepo
from infra.persistence.object_store import ObjectStore
from document.application.preparation import DocumentPreparationService
from document.repositories.document_repository import DocumentPreparationState, DocumentRepo
from document.repositories.profile_repository import ProfileRepo
from document.repositories.source_repository import SourceRepo
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SOURCE_PARSER_VERSION = "source-runtime.v2"
DOCUMENT_ANALYSIS_VERSION = DOCUMENT_PROFILE_PROMPT_VERSION
SourceArtifactBuilder = Callable[..., Awaitable[SourceArtifactBundle]]


def _stage_fingerprint(stage: str, **values: str) -> str:
    payload = json.dumps(
        {"stage": stage, **values},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hash_sha256(payload.encode("utf-8")).hexdigest()


def source_fingerprint(
    *,
    sha256: str,
    parser_version: str,
) -> str:
    return _stage_fingerprint(
        "source",
        document_sha256=str(sha256),
        parser_version=str(parser_version),
    )


def profile_fingerprint(
    *,
    source_fingerprint: str,
    profile_version: str,
    connection_id: str | None = None,
) -> str:
    # Keep historical fingerprints readable for already completed runs.
    model = {"model_connection_id": connection_id} if connection_id is not None else {}
    return _stage_fingerprint(
        "profile",
        source_fingerprint=str(source_fingerprint),
        profile_version=str(profile_version),
        **model,
    )


async def accept_document_preparation(
    workspace_id: str,
    document_id: str,
    *,
    user_id: str,
) -> DocumentPreparationState:
    """Start or reuse preparation of one workspace document in-process."""

    await workspace_service.get_workspace_for_user(workspace_id, user_id)

    document = await workspace_service.get_document(
        workspace_id,
        document_id,
    )
    assignment = await ModelConnectionRepo.read_assignment("document_profile")
    if assignment is None:
        raise ServiceUnavailableException(
            "Ask an administrator to assign a processing model.",
            data={"code": "processing_model_unassigned", "purpose": "document_profile"},
        )
    connection_id = assignment.connection_id
    source_identity, profile_identity = fingerprints_for(document.document, connection_id)
    current = await DocumentRepo.read_preparation(workspace_id, document_id)
    if await _can_reuse_document_preparation(
        workspace_id, document, source_identity, profile_identity
    ):
        return current
    if current.status == "processing" and current.input_fingerprint == profile_identity:
        return current
    state = await DocumentRepo.start_preparation(
        workspace_id=workspace_id,
        document_id=document_id,
        input_fingerprint=profile_identity,
    )
    asyncio.create_task(
        execute_document_preparation(
            workspace_id=workspace_id,
            document_id=document_id,
            workspace=workspace_files.Workspace,
            object_store=object_store.Store,
            source_artifact_builder=build_source_artifacts,
            model_connection_id=connection_id,
        )
    )
    return state


async def _can_reuse_document_preparation(
    workspace_id: str, record: StoredDocument, source_identity: str, profile_identity: str
) -> bool:
    if (
        record.status != "ready"
        or record.preparation_fingerprint != profile_identity
        or record.profile_fingerprint != profile_identity
        or record.source_fingerprint != source_identity
    ):
        return False
    profile = await ProfileRepo.read(
        workspace_id,
        record.document.document_id,
    )
    if profile is None or profile.profile_fingerprint != profile_identity:
        return False
    return (
        await SourceRepo.read_document(
            workspace_id,
            record.document.document_id,
        )
        is not None
    )


async def _parse_document_sources(
    workspace_id: str,
    record: StoredDocument,
    *,
    workspace: FileWorkspace,
    object_store: ObjectStore,
    source_artifact_builder: SourceArtifactBuilder,
    work_dir: Path,
) -> SourceDocument:
    document = record.document
    input_dir = work_dir / "input"
    input_dir.mkdir()
    parser_file = input_dir / ("source" + Path(document.filename).suffix.lower())
    payload = await asyncio.to_thread(object_store.read, record.storage_key, document.sha256)
    await asyncio.to_thread(parser_file.write_bytes, payload)
    parser_task = asyncio.create_task(
        source_artifact_builder(
            config=_source_parser_config(
                workspace_id, workspace=workspace, work_dir=work_dir
            ),
            input_documents=pd.DataFrame(
                [
                    {
                        "id": document.document_id,
                        "source_path": parser_file.name,
                        "source_type": Path(document.filename).suffix.lstrip("."),
                        "title": document.filename,
                        "creation_date": record.created_at,
                        "text": None,
                    }
                ]
            ),
        )
    )
    try:
        bundle = await asyncio.shield(parser_task)
    except asyncio.CancelledError:
        await asyncio.gather(parser_task, return_exceptions=True)
        raise
    parsed = bundle.to_documents()
    if len(parsed) != 1 or parsed[0].document_id != document.document_id:
        raise RuntimeError("Source parser returned the wrong document identity")
    source_document = parsed[0]
    figures = []
    referenced_assets: set[str] = set()
    for figure in source_document.figures:
        image_path = str(figure.image_path or "").strip()
        if not image_path:
            figures.append(figure)
            continue
        payload = bundle.figure_assets.get(image_path)
        if payload is None or not figure.asset_sha256:
            raise RuntimeError(f"Source figure asset is incomplete: {figure.figure_id}")
        referenced_assets.add(image_path)
        storage_key = workspace_service.write_figure_asset(
            workspace_id,
            document.document_id,
            image_path,
            payload,
            figure.asset_sha256,
            object_store=object_store,
        )
        figures.append(
            replace(
                figure,
                image_path=storage_key,
                image_size_bytes=len(payload),
            )
        )
    unreferenced_assets = set(bundle.figure_assets) - referenced_assets
    if unreferenced_assets:
        raise RuntimeError(
            "Source figure assets have no metadata rows: "
            + ", ".join(sorted(unreferenced_assets))
        )
    return replace(source_document, figures=tuple(figures))


def _source_parser_config(
    workspace_id: str,
    *,
    workspace: FileWorkspace,
    work_dir: Path,
) -> SourceParserConfig:
    paths = workspace.get_paths(workspace_id)
    return SourceParserConfig(
        root_dir=str(paths.workspace_dir),
        input=InputConfig(
            storage=InputStorageConfig(base_dir=str(work_dir / "input")),
            file_type="document",
            encoding="utf-8",
            file_pattern=r".*\.(txt|pdf)$",
        ),
        output=StorageConfig(base_dir=str(work_dir)),
    )


async def _check_preparation_input(
    db: AsyncSession,
    *,
    workspace_id: str,
    document_id: str,
    input_fingerprint: str,
    connection_id: str | None,
) -> StoredDocument:
    record = await workspace_service.get_document(workspace_id, document_id, db=db)
    if (
        preparation_fingerprint_for(record.document, connection_id) != input_fingerprint
    ):
        raise ValueError("document preparation input changed")
    return record


def preparation_error_message(stage: str | None) -> str:
    return {
        "source_parsing": "Document parsing failed. Check the file and retry preparation.",
        "document_profile": "Paper classification failed. Parsed Sources are preserved; retry preparation.",
        "interrupted": "Document preparation was interrupted by a backend restart. Retry preparation.",
    }.get(stage, "Document preparation failed. Retry preparation.")


async def execute_document_preparation(
    *,
    workspace_id: str,
    document_id: str,
    workspace: FileWorkspace,
    object_store: ObjectStore,
    source_artifact_builder: SourceArtifactBuilder,
    profile_extractor: DocumentProfileExtractor | None = None,
) -> DocumentPreparationState:
    stage = "source_parsing"
    warnings: list[str] = []
    assignment = await ModelConnectionRepo.read_assignment("document_profile")
    connection_id = assignment.connection_id if assignment is not None else None
    preparation = DocumentPreparationService(
        repository=DocumentRepo,
        artifacts=SourceRepo,
        profiles=ProfileRepo,
    )
    try:
        async with AsyncSessionLocal() as db, db.begin():
            record = await workspace_service.get_document(workspace_id, document_id, db=db)
            source_identity, profile_identity = fingerprints_for(record.document, connection_id)
            await DocumentRepo.update_preparation(
                workspace_id=workspace_id,
                document_id=document_id,
                status="processing",
                current_stage=stage,
                progress_percent=5,
                db=db,
            )
        source_document = await SourceRepo.read_document(
            workspace_id, document_id
        )
        if (
            source_document is None
            or record.source_fingerprint != source_identity
        ):
            temporary_root = (
                workspace.get_paths(workspace_id).output_dir / "preparation"
            )
            temporary_root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(
                prefix=f"{document_id}-", dir=temporary_root
            ) as work_dir:
                source_document = await _parse_document_sources(
                    workspace_id,
                    record,
                    workspace=workspace,
                    object_store=object_store,
                    source_artifact_builder=source_artifact_builder,
                    work_dir=Path(work_dir),
                )
            source_document = replace(
                source_document,
                metadata={
                    **source_document.metadata,
                    "parser_version": SOURCE_PARSER_VERSION,
                    "source_fingerprint": source_identity,
                },
            )
            async with AsyncSessionLocal() as db, db.begin():
                await _check_preparation_input(
                    db,
                    workspace_id=workspace_id,
                    document_id=document_id,
                    input_fingerprint=profile_identity,
                    connection_id=connection_id,
                )
                source_result = await preparation.parse_source(
                    workspace_id=workspace_id,
                    document_id=document_id,
                    parsed=source_document,
                    db=db,
                )
                await DocumentRepo.update_preparation(
                    workspace_id=workspace_id,
                    document_id=document_id,
                    status="processing",
                    current_stage=stage,
                    progress_percent=35,
                    db=db,
                )
            try:
                references = (
                    source_reference_extraction_service.extract_source_references(
                        (source_document,)
                    )
                )
                async with AsyncSessionLocal() as db, db.begin():
                    await _check_preparation_input(
                        db,
                        workspace_id=workspace_id,
                        document_id=document_id,
                        input_fingerprint=profile_identity,
                        connection_id=connection_id,
                    )
                    await SourceRepo.replace_document_references(
                        document_id, references, db=db
                    )
            except Exception:
                warnings.append(
                    "Source reference extraction failed; Source remains available."
                )
                logger.warning(
                    "Source reference extraction failed document_id=%s",
                    document_id,
                    exc_info=True,
                )
        stage = "document_profile"
        async with AsyncSessionLocal() as db, db.begin():
            await DocumentRepo.update_preparation(
                workspace_id=workspace_id,
                document_id=document_id,
                current_stage=stage,
                progress_percent=50,
                db=db,
            )
        current = await workspace_service.get_document(workspace_id, document_id)
        profile = (await ProfileRepo.read(workspace_id, document_id)
                   if current.profile_fingerprint == profile_identity else None)
        if (
            profile is None
            or current.profile_fingerprint != profile_identity
            or profile.source_fingerprint != source_identity
        ):
            with ExitStack() as clients:
                if profile_extractor is None:
                    connection = (
                        await ModelConnectionRepo.read(connection_id) if connection_id else None
                    )
                    if connection is None:
                        raise ServiceUnavailableException(
                            "Prepare the document with an assigned model.",
                            data={"code": "processing_model_unavailable"},
                        )
                    client = clients.enter_context(OpenAI(
                        **provider_options(connection),
                        http_client=httpx.Client(follow_redirects=False),
                    ))
                    profile_extractor = DocumentProfileExtractor(client=client, model=connection.model)
                profile = await document_profile_service.build_document_profile(
                    workspace_id,
                    document_id,
                    source_fingerprint=source_identity,
                    profile_fingerprint=profile_identity,
                    extractor=profile_extractor,
                )
        async with AsyncSessionLocal() as db, db.begin():
            await _check_preparation_input(
                db,
                workspace_id=workspace_id,
                document_id=document_id,
                input_fingerprint=profile_identity,
                connection_id=connection_id,
            )
            await preparation.save_profile(
                workspace_id=workspace_id, document_id=document_id, source_version=source_identity,
                profile=profile, db=db,
            )
            return await DocumentRepo.update_preparation(
                workspace_id=workspace_id,
                document_id=document_id,
                status="ready",
                current_stage="ready",
                progress_percent=100,
                progress_detail={"phase": "ready"},
                preparation_fingerprint=profile_identity,
                warnings=tuple(warnings),
                finished=True,
                db=db,
            )
    except Exception:
        logger.exception(
            "Document preparation failed document_id=%s stage=%s", document_id, stage
        )
        async with AsyncSessionLocal() as db, db.begin():
            return await DocumentRepo.update_preparation(
                workspace_id=workspace_id,
                document_id=document_id,
                status="partial_success" if stage == "document_profile" else "failed",
                current_stage=stage,
                progress_detail={"phase": stage},
                errors=(preparation_error_message(stage),),
                warnings=tuple(warnings),
                finished=True,
                db=db,
            )


def preparation_fingerprint_for(document: Document, connection_id: str | None = None) -> str:
    return fingerprints_for(document, connection_id)[1]


def fingerprints_for(document: Document, connection_id: str | None = None) -> tuple[str, str]:
    source_identity = source_fingerprint(
        sha256=document.sha256,
        parser_version=SOURCE_PARSER_VERSION,
    )
    profile_identity = profile_fingerprint(
        source_fingerprint=source_identity,
        profile_version=DOCUMENT_PROFILE_PROMPT_VERSION,
        connection_id=connection_id,
    )
    return source_identity, profile_identity
