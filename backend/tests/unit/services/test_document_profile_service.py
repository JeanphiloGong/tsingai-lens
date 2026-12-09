from __future__ import annotations
from workspace.application import workspace_service
from document.application import import_service as source_import_service

from types import ModuleType

import pandas as pd
import pytest
from document.application import profile_extraction as profile_extraction
from document.application import profile_service as document_profile_service
from document.application.profile_extraction import (
    DocumentProfileExtractionError,
    DocumentProfileModelOutput,
)
from document.application.profile_service import DocumentProfilesNotReadyError
from document.domain.profile import DocumentProfile
from document.domain.source import SourceDocument
from infra.persistence import database
from infra.source.mapping.plain_text_artifacts import build_plain_text_blocks
from document.repositories.profile_repository import ProfileRepository
from document.repositories.source_repository import SourceRepository
from tests.support.postgres import seed_workspace
from tests.support.source_artifacts import build_source_documents

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _build_profile_service(tmp_path, *, postgres_session_factory):
    document_profile_service.workspace_service = workspace_service
    document_profile_service.SourceRepo = SourceRepository()
    document_profile_service.ProfileRepo = ProfileRepository()
    return workspace_service, document_profile_service


async def _write_source_artifacts(
    profile_service: ModuleType,
    workspace_id: str,
    documents: pd.DataFrame,
    text_units: pd.DataFrame | None = None,
) -> None:
    blocks = build_plain_text_blocks(documents, text_units)
    source_documents = build_source_documents(
        documents=documents.to_dict(orient="records"),
        text_units=([] if text_units is None else text_units.to_dict(orient="records")),
        blocks=blocks.to_dict(orient="records"),
    )
    for document in source_documents:
        await seed_workspace(
            database.AsyncSessionLocal,
            workspace_id,
            document_ids=(document.document_id,),
        )
        await profile_service.SourceRepo.replace_document(
            workspace_id,
            document,
        )


async def _build_profiles(
    profile_service: ModuleType,
    workspace_id: str,
    *,
    extractor=None,
) -> tuple[DocumentProfile, ...]:
    if extractor is None:
        extractor = profile_extraction.build_default_document_profile_extractor()
    documents = await profile_service.SourceRepo.read_workspace_documents(
        workspace_id
    )
    result = tuple(
        [
            await profile_service.build_document_profile(
                workspace_id,
                document.document_id,
                source_fingerprint=f"source-{document.document_id}",
                profile_fingerprint=f"profile-{document.document_id}",
                extractor=extractor,
            )
            for document in documents
        ]
    )
    for profile in result:
        await profile_service.ProfileRepo.replace(workspace_id, profile)
    return result


async def test_document_profile_service_builds_profiles_and_summary(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspace_service, profile_service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Profiled Workspace")
    workspace_id = workspace.workspace.workspace_id

    documents = pd.DataFrame(
        [
            {
                "id": "exp-1",
                "title": "Composite Experimental Study",
                "text": "\n".join(
                    [
                        "Experimental Section",
                        "Powders were mixed in ethanol and stirred for 2 h.",
                        "The slurry was dried at 80 C and annealed at 600 C under Ar.",
                        "Characterization",
                        "XRD and SEM were used to characterize the powders.",
                    ]
                ),
            },
            {
                "id": "rev-1",
                "title": "A Review of Composite Fillers",
                "text": "This review summarizes recent advances in epoxy composite fillers.",
            },
            {
                "id": "mix-1",
                "title": "Review and Experimental Notes on Ceramic Coatings",
                "text": "\n".join(
                    [
                        "This review also reports a small validation study.",
                        "Experimental Section",
                        "Solutions were mixed and heated at 90 C for 4 h.",
                        "Characterization",
                        "SEM was used to inspect the coating.",
                    ]
                ),
            },
        ]
    )
    text_units = pd.DataFrame(
        [
            {
                "id": "tu-exp-1",
                "text": "Powders were mixed in ethanol and stirred for 2 h.",
                "document_ids": ["exp-1"],
            },
            {
                "id": "tu-exp-2",
                "text": "The slurry was dried at 80 C and annealed at 600 C under Ar.",
                "document_ids": ["exp-1"],
            },
            {
                "id": "tu-mix-1",
                "text": "Solutions were mixed and heated at 90 C for 4 h.",
                "document_ids": ["mix-1"],
            },
        ]
    )
    await _write_source_artifacts(profile_service, workspace_id, documents, text_units)
    await _build_profiles(profile_service, workspace_id)

    payload = await profile_service.list_document_profiles(
        workspace_id, user_id="local-user"
    )

    assert payload["count"] == 3
    items = {item["document_id"]: item for item in payload["items"]}
    assert items["exp-1"]["title"] == "Composite Experimental Study"
    assert items["exp-1"]["doc_type"] == "experimental"
    assert items["rev-1"]["doc_type"] == "review"
    assert items["mix-1"]["doc_type"] == "mixed"
    assert payload["summary"]["by_doc_type"] == {
        "experimental": 1,
        "mixed": 1,
        "review": 1,
    }
    stored = await profile_service.ProfileRepo.list_workspace(workspace_id)
    assert len(stored) == 3


async def test_document_profile_service_does_not_duplicate_source_filename(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, profile_service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Profiled Workspace")
    workspace_id = workspace.workspace.workspace_id
    document_record = await source_import_service.add_document(
        workspace_id,
        "wang_2024_battery.txt",
        b"Experimental Section\nThe slurry was stirred for 2 h at 80 C.",
        user_id="local-user",
    )

    documents = pd.DataFrame(
        [
            {
                "id": "doc-1",
                "title": document_record.storage_key,
                "text": "\n".join(
                    [
                        "Experimental Section",
                        "The slurry was stirred for 2 h at 80 C.",
                        "Characterization",
                        "XRD was used to characterize the powders.",
                    ]
                ),
            }
        ]
    )
    text_units = pd.DataFrame(
        [
            {
                "id": "tu-1",
                "text": "The slurry was stirred for 2 h at 80 C.",
                "document_ids": ["doc-1"],
            }
        ]
    )
    await _write_source_artifacts(profile_service, workspace_id, documents, text_units)
    await _build_profiles(profile_service, workspace_id)

    payload = await profile_service.list_document_profiles(
        workspace_id, user_id="local-user"
    )

    item = payload["items"][0]
    assert item["document_id"] == "doc-1"
    assert item["title"] is None
    assert "source_filename" not in item
    assert item["doc_type"] == "experimental"


async def test_document_profile_service_combines_filters_before_paginating(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspace_service, profile_service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Searchable Profiles")
    workspace_id = workspace.workspace.workspace_id
    for row in (
        {
            "document_id": "doc-1",
            "title": "Laser processing of Ti-6Al-4V",
            "doc_type": "experimental",
            "profile_warnings": [],
        },
        {
            "document_id": "doc-2",
            "title": "Laser fatigue response of titanium",
            "doc_type": "review",
            "profile_warnings": ["classification_uncertain"],
        },
        {
            "document_id": "doc-3",
            "title": "Stainless steel review",
            "doc_type": "review",
            "profile_warnings": ["insufficient_content"],
        },
        {
            "document_id": "doc-4",
            "title": "Laser review without warnings",
            "doc_type": "review",
            "profile_warnings": [],
        },
    ):
        await seed_workspace(
            postgres_session_factory, workspace_id, document_ids=(row["document_id"],)
        )
        await profile_service.ProfileRepo.replace(
            workspace_id,
            DocumentProfile(
                document_id=row["document_id"],
                description=row["title"],
                doc_type=row["doc_type"],
                source_fingerprint="source-test",
                profile_fingerprint=f"profile-{row['document_id']}",
                profile_version="document_profile.v2",
                generated_at="2026-01-01T00:00:00Z",
            ),
        )

    filtered = await profile_service.list_document_profiles(
        workspace_id,
        query=" LASER ",
        offset=0,
        limit=1,
        doc_type="review",
        user_id="local-user",
    )

    assert filtered["total"] == 1
    assert filtered["count"] == 1
    assert filtered["items"][0]["document_id"] == "doc-2"
    assert filtered["summary"]["total_documents"] == 4


async def test_document_profile_service_short_circuits_insufficient_content(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
):
    class ExplodingExtractor:
        def extract_document_profile(self, payload):  # noqa: ANN001
            raise AssertionError("extract_document_profile should not be called")

    document_profile_service.workspace_service = workspace_service
    document_profile_service.SourceRepo = SourceRepository()
    document_profile_service.ProfileRepo = ProfileRepository()
    profile_service = document_profile_service
    workspace = await workspace_service.create_workspace(
        "Sparse Profiles"
    )
    workspace_id = workspace.workspace.workspace_id
    documents = pd.DataFrame([{"id": "paper-1", "title": "", "text": ""}])
    text_units = pd.DataFrame(columns=["id", "text", "document_ids"])
    await _write_source_artifacts(profile_service, workspace_id, documents, text_units)
    await _build_profiles(
        profile_service, workspace_id, extractor=ExplodingExtractor()
    )

    payload = await profile_service.list_document_profiles(
        workspace_id, user_id="local-user"
    )

    item = payload["items"][0]
    assert item["doc_type"] == "uncertain"
    assert item["profile_warnings"] == ["insufficient_content"]


async def test_document_profile_service_continues_after_one_model_format_failure(
    tmp_path,
    caplog,
    *,
    postgres_session_factory,
    workspace_files,
):
    class OneFailedProfileExtractor:
        def __init__(self) -> None:
            self.last_trace = None

        def extract_document_profile(self, payload):  # noqa: ANN001
            if payload["title"] == "Unparseable model response":
                self.last_trace = {
                    "task_type": "document_profile",
                    "prompt_version": "document_profile.v1",
                    "model": "test-model",
                    "extraction_mode": "json_text",
                    "trace_status": "failed",
                    "elapsed_s": 0.25,
                    "messages": [{"role": "user", "content": "paper content"}],
                    "raw_output": "classification: experimental",
                    "parsed_output": None,
                    "error": "structured extraction returned no JSON object",
                    "attempts": [
                        {
                            "attempt": 1,
                            "finish_reason": "stop",
                            "response_chars": 28,
                            "response_preview": "classification: experimental",
                            "error": "structured extraction returned no JSON object",
                        },
                        {
                            "attempt": 2,
                            "finish_reason": "stop",
                            "response_chars": 28,
                            "response_preview": "classification: experimental",
                            "error": "structured extraction returned no JSON object",
                        },
                    ],
                }
                raise DocumentProfileExtractionError(
                    "document profile model returned invalid structured output"
                )
            return DocumentProfileModelOutput(
                doc_type="experimental",
                profile_warnings=[],
                confidence=0.9,
            )

        def consume_last_trace(self):
            trace = self.last_trace
            self.last_trace = None
            return trace

    document_profile_service.workspace_service = workspace_service
    document_profile_service.SourceRepo = SourceRepository()
    document_profile_service.ProfileRepo = ProfileRepository()
    profile_service = document_profile_service
    workspace = await workspace_service.create_workspace(
        "Partial Profiles"
    )
    workspace_id = workspace.workspace.workspace_id
    documents = pd.DataFrame(
        [
            {
                "id": "paper-failed",
                "title": "Unparseable model response",
                "text": "This paper reports a materials experiment.",
            },
            {
                "id": "paper-success",
                "title": "Valid experimental paper",
                "text": "This study varies laser power and measures density.",
            },
        ]
    )
    await _write_source_artifacts(profile_service, workspace_id, documents)

    with caplog.at_level("WARNING"):
        profiles = await _build_profiles(
            profile_service, workspace_id, extractor=OneFailedProfileExtractor()
        )

    records = {
        profile["document_id"]: profile
        for profile in (
            await profile_service.list_document_profiles(
                workspace_id, user_id="local-user"
            )
        )["items"]
    }
    assert records["paper-failed"]["doc_type"] == "uncertain"
    assert records["paper-failed"]["confidence"] == 0.0
    assert records["paper-failed"]["profile_warnings"] == [
        "document_profile_extraction_failed"
    ]
    assert records["paper-failed"]["profile_status"] == "extraction_failed"
    assert records["paper-success"]["profile_status"] == "completed"
    assert records["paper-success"]["doc_type"] == "experimental"
    failure_log = next(
        record.getMessage()
        for record in caplog.records
        if "Document profile classification unavailable" in record.getMessage()
    )
    assert f"workspace_id={workspace_id}" in failure_log
    assert "document_id=paper-failed" in failure_log
    assert '"model":"test-model"' in failure_log
    assert '"error":"structured extraction returned no JSON object"' in failure_log
    assert '"attempt":1' in failure_log
    assert '"attempt":2' in failure_log
    assert "paper content" not in failure_log


async def test_document_profile_read_does_not_build_missing_profiles(
    tmp_path,
    monkeypatch,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspace_service, profile_service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Read Only Profiles")
    workspace_id = workspace.workspace.workspace_id

    def fail_build(workspace_id: str):  # noqa: ANN001
        raise AssertionError(f"build should not run from read path: {workspace_id}")

    monkeypatch.setattr(profile_service, "build_document_profile", fail_build)

    with pytest.raises(DocumentProfilesNotReadyError):
        await profile_service.read_document_profiles(workspace_id)


async def test_document_profile_service_round_trips_repository_storage_fields(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspace_service, profile_service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Round Trip Profiles")
    workspace_id = workspace.workspace.workspace_id
    documents = pd.DataFrame(
        [
            {
                "id": "paper-1",
                "title": "Composite Experimental Study",
                "text": "\n".join(
                    [
                        "Experimental Section",
                        "Powders were mixed in ethanol and stirred for 2 h.",
                        "The slurry was dried at 80 C and annealed at 600 C under Ar.",
                        "Characterization",
                        "XRD and SEM were used to characterize the powders.",
                    ]
                ),
            }
        ]
    )
    text_units = pd.DataFrame(
        [
            {
                "id": "tu-1",
                "text": "Powders were mixed in ethanol and stirred for 2 h.",
                "document_ids": ["paper-1"],
            }
        ]
    )
    await _write_source_artifacts(profile_service, workspace_id, documents, text_units)
    await _build_profiles(profile_service, workspace_id)

    restored = await profile_service.read_document_profiles(workspace_id)
    assert isinstance(
        (
            await profile_service.get_document_profile(
                workspace_id, restored[0].document_id, user_id="local-user"
            )
        )["profile_warnings"],
        list,
    )


async def test_single_paper_reads_do_not_hydrate_other_papers(
    tmp_path,
    monkeypatch,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspaces, service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspaces.create_workspace("Twenty papers")
    workspace_id = workspace.workspace.workspace_id
    for index in range(20):
        await seed_workspace(
            database.AsyncSessionLocal, workspace_id, document_ids=(f"doc_{index}",)
        )
        await service.SourceRepo.replace_document(
            workspace_id,
            SourceDocument(
                document_id=f"doc_{index}",
                document_order=index,
                title=f"Paper {index}",
                text=f"Measured porosity {index}%.",
            ),
        )
        await seed_workspace(
            database.AsyncSessionLocal, workspace_id, document_ids=(f"doc_{index}",)
        )
        await service.ProfileRepo.replace(
            workspace_id,
            DocumentProfile(
                document_id=f"doc_{index}",
                description=f"Paper {index}",
                doc_type="experimental",
                source_fingerprint="source-test",
                profile_fingerprint=f"profile-{index}",
                profile_version="document_profile.v2",
                generated_at="2026-01-01T00:00:00Z",
            ),
        )

    async def reject_workspace_read(*args, **kwargs):
        pytest.fail("A single-paper read must not load the workspace")

    monkeypatch.setattr(
        service.SourceRepo,
        "read_workspace_documents",
        reject_workspace_read,
    )
    monkeypatch.setattr(
        service.ProfileRepo, "list_workspace", reject_workspace_read
    )
    content = await service.get_document_content(
        workspace_id, "doc_7", user_id="local-user"
    )
    assert content["content_text"] == "Measured porosity 7%."
    assert content["title"] == "Paper 7"
    assert content["blocks"][0]["text"] == content["content_text"]
    assert (
        await service.get_document_profile(workspace_id, "doc_7", user_id="local-user")
    )["document_id"] == "doc_7"


@pytest.mark.parametrize("has_other_source", [False, True])
async def test_missing_content_preserves_not_ready_vs_not_found_without_hydration(
    tmp_path,
    monkeypatch,
    has_other_source,
    *,
    postgres_session_factory,
    workspace_files,
):
    from document.application.profile_service import (
        DocumentContentNotReadyError,
        DocumentNotFoundError,
    )

    workspaces, service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace_id = (await workspaces.create_workspace('Missing source')).workspace.workspace_id
    if has_other_source:
        await seed_workspace(
            database.AsyncSessionLocal, workspace_id, document_ids=("other",)
        )
        await service.SourceRepo.replace_document(
            workspace_id,
            SourceDocument(
                document_id="other", document_order=0, title=None, text="Other paper"
            ),
        )

    async def reject_workspace_read(*args, **kwargs):
        pytest.fail("Absence checks must not hydrate other papers")

    monkeypatch.setattr(
        service.SourceRepo,
        "read_workspace_documents",
        reject_workspace_read,
    )
    expected = (
        DocumentNotFoundError if has_other_source else DocumentContentNotReadyError
    )
    with pytest.raises(expected):
        await service.get_document_content(
            workspace_id, "missing", user_id="local-user"
        )


@pytest.mark.parametrize(
    "metadata,title,expected_title,expected_filename",
    [
        (
            {
                "parsed_title": "Parsed scientific title",
                "source_path": "folder/paper.pdf",
            },
            "Raw title",
            "Parsed scientific title",
            "paper.pdf",
        ),
        ({"title": "Metadata title"}, None, "Metadata title", "doc_a.txt"),
        ({"source_filename": "paper.pdf"}, "paper.pdf", None, "paper.pdf"),
        ({}, "doc_a", None, "doc_a.txt"),
    ],
)
async def test_typed_document_metadata_preserves_title_and_filename_fallbacks(
    tmp_path,
    metadata,
    title,
    expected_title,
    expected_filename,
    *,
    postgres_session_factory,
    workspace_files,
):
    workspaces, service = _build_profile_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace_id = (await workspaces.create_workspace('Metadata')).workspace.workspace_id
    await seed_workspace(
        database.AsyncSessionLocal, workspace_id, document_ids=("doc_a",)
    )
    await service.SourceRepo.replace_document(
        workspace_id,
        SourceDocument(
            document_id="doc_a",
            document_order=0,
            title=title,
            text="Measured density.",
            metadata=metadata,
        ),
    )
    content = await service.get_document_content(
        workspace_id, "doc_a", user_id="local-user"
    )
    assert content["title"] == expected_title
    assert content["source_filename"] == expected_filename
