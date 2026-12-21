from __future__ import annotations
from workspace.application import workspace_service
from document.application import import_service as source_import_service

from hashlib import sha256
from io import BytesIO

import pytest
from document.application import markdown as document_markdown_service
from document.application.markdown import (
    DocumentMarkdownNotReadyError,
    SourceDocumentNotFoundError,
)
from infra.persistence import database
from pypdf import PdfWriter
from document.repositories.source_repository import SourceRepository
from tests.support.postgres import seed_workspace
from tests.support.source_artifacts import build_source_documents

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _build_markdown_service(tmp_path, *, postgres_session_factory):
    source_repository = SourceRepository()
    document_markdown_service.workspace_service = workspace_service
    document_markdown_service.SourceRepo = source_repository
    return workspace_service, document_markdown_service


async def _store_source_documents(repository, workspace_id, documents) -> None:
    for document in documents:
        await seed_workspace(
            database.AsyncSessionLocal,
            workspace_id,
            document_ids=(document.document_id,),
        )
        await repository.replace_document(workspace_id, document)


async def test_document_markdown_service_projects_source_blocks_and_tables(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Markdown Workspace")
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": "paper-1",
                    "title": "Battery Paper",
                    "text": "ignored when block structure is available",
                    "metadata": {
                        "source_filename": "battery.pdf",
                        "source_parser": "docling",
                    },
                }
            ],
            blocks=[
                {
                    "document_id": "paper-1",
                    "block_id": "blk-title",
                    "block_type": "title",
                    "block_order": 1,
                    "text": "Battery Paper",
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-abstract-heading",
                    "block_type": "heading",
                    "block_order": 2,
                    "heading_level": 1,
                    "text": "Abstract",
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-abstract",
                    "block_type": "paragraph",
                    "block_order": 3,
                    "heading_path": "Abstract",
                    "text": "Conductivity improved to 12 mS/cm.",
                    "text_unit_ids": ["tu-abstract"],
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-list",
                    "block_type": "list_item",
                    "block_order": 4,
                    "heading_path": "Abstract",
                    "text": "Annealed at 700 C.",
                    "page": 2,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-table-caption",
                    "block_type": "table_caption",
                    "block_order": 6,
                    "heading_path": "Results",
                    "text": "Table 1. Mechanical properties.",
                    "page": 3,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-results-heading",
                    "block_type": "heading",
                    "block_order": 5,
                    "heading_level": 1,
                    "heading_path": "Results",
                    "text": "Results",
                    "page": 3,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-results",
                    "block_type": "paragraph",
                    "block_order": 8,
                    "heading_path": "Results",
                    "text": "Results section text appears before the table.",
                    "page": 3,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-refs-heading",
                    "block_type": "heading",
                    "block_order": 10,
                    "heading_level": 1,
                    "heading_path": "References",
                    "text": "References",
                    "page": 10,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-ref",
                    "block_type": "paragraph",
                    "block_order": 11,
                    "heading_path": "References",
                    "text": "Reference text should appear in the paper reader.",
                    "page": 10,
                },
            ],
            tables=[
                {
                    "document_id": "paper-1",
                    "table_id": "tbl-1",
                    "table_order": 1,
                    "caption_text": "Table 1. Mechanical properties.",
                    "caption_block_id": "blk-table-caption",
                    "page": 3,
                    "heading_path": "Results",
                    "column_headers": [
                        "Sample",
                        "Mechanical properties > Yield strength (MPa)",
                        "Mechanical properties > Elongation (%)",
                    ],
                    "table_matrix": [
                        ["Sample", "Mechanical properties", "Mechanical properties"],
                        ["Sample", "Yield strength (MPa)", "Elongation (%)"],
                        ["as-SLM", "920", "8.4"],
                        ["HIP-SLM", "975", "12.4"],
                    ],
                    "header_row_count": 2,
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert payload["title"] == "Battery Paper"
    assert payload["source_filename"] == "battery.pdf"
    assert payload["parser"] == "docling"
    assert "# Battery Paper" in payload["markdown"]
    assert "## Abstract" in payload["markdown"]
    assert "Conductivity improved to 12 mS/cm." in payload["markdown"]
    assert "- Annealed at 700 C." in payload["markdown"]
    assert "## Results" in payload["markdown"]
    assert "Results section text appears before the table." in payload["markdown"]
    assert "**Table.** Table 1. Mechanical properties." in payload["markdown"]
    assert (
        "| Sample | Mechanical properties > Yield strength (MPa) | "
        "Mechanical properties > Elongation (%) |"
    ) in payload["markdown"]
    assert "| as-SLM | 920 | 8.4 |" in payload["markdown"]
    assert "| HIP-SLM | 975 | 12.4 |" in payload["markdown"]
    assert (
        "| Sample | Yield strength (MPa) | Elongation (%) |" not in payload["markdown"]
    )
    assert "## References" in payload["markdown"]
    assert "Reference text should appear in the paper reader." in payload["markdown"]
    assert payload["warnings"] == []
    assert payload["markdown"].index("## Results") < payload["markdown"].index(
        "Results section text appears before the table."
    )
    assert payload["markdown"].index(
        "Results section text appears before the table."
    ) < (payload["markdown"].index("**Table.** Table 1. Mechanical properties."))
    assert payload["markdown"].index("**Table.** Table 1. Mechanical properties.") < (
        payload["markdown"].index("## References")
    )

    source_map = {item["artifact_id"]: item for item in payload["source_map"]}
    assert source_map["blk-abstract"]["artifact_type"] == "block"
    assert source_map["blk-abstract"]["text_unit_ids"] == ["tu-abstract"]
    assert source_map["blk-abstract"]["heading_path"] == "Abstract"
    assert source_map["tbl-1"]["artifact_type"] == "table"
    assert source_map["tbl-1"]["table_id"] == "tbl-1"


async def test_document_markdown_preserves_headerless_table_measurements(
    tmp_path,
    postgres_session_factory,
    *,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Headerless measurements")
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[{"id": "paper-1", "title": "Densification measurements"}],
            tables=[
                {
                    "table_id": "table-1",
                    "document_id": "paper-1",
                    "column_headers": ["column_1", "column_2"],
                    "table_matrix": [["200 W", "99.5%"], ["250 W", "99.9%"]],
                    "header_row_count": 0,
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert "| column_1 | column_2 |" in payload["markdown"]
    assert "| 200 W | 99.5% |" in payload["markdown"]
    assert "| 250 W | 99.9% |" in payload["markdown"]


async def test_document_markdown_service_projects_figure_images(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Figure Markdown Workspace",
    )
    workspace_id = workspace.workspace.workspace_id
    scratch_asset = (
        workspace_files.get_paths(workspace_id).output_dir
        / "image_assets"
        / "fig-1.png"
    )
    scratch_asset.parent.mkdir(parents=True, exist_ok=True)
    scratch_asset.write_bytes(b"fake-png")
    asset_sha256 = sha256(b"fake-png").hexdigest()
    storage_key = workspace_service.write_figure_asset(
        workspace_id,
        "build-figure",
        "image_assets/fig-1.png",
        b"fake-png",
        asset_sha256,
        object_store=object_store,
    )
    scratch_asset.unlink()
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": "paper-1",
                    "title": "Figure Paper",
                    "text": "ignored when figure structure is available",
                }
            ],
            figures=[
                {
                    "document_id": "paper-1",
                    "figure_id": "fig-1",
                    "figure_order": 1,
                    "figure_label": "Fig. 1",
                    "caption_text": "Fig. 1. Microstructure after annealing.",
                    "page": 4,
                    "heading_path": "Results",
                    "image_path": storage_key,
                    "image_mime_type": "image/png",
                    "image_width": 640,
                    "image_height": 360,
                    "asset_sha256": asset_sha256,
                    "image_size_bytes": len(b"fake-png"),
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert (
        f"![Fig. 1](/api/v1/workspaces/{workspace_id}/documents/"
        "paper-1/figures/fig-1/image)"
    ) in payload["markdown"]
    assert "**Figure.** Fig. 1. Microstructure after annealing." in payload["markdown"]
    source_map = {item["artifact_id"]: item for item in payload["source_map"]}
    assert source_map["fig-1"]["artifact_type"] == "figure"
    assert source_map["fig-1"]["figure_id"] == "fig-1"


async def test_document_markdown_service_keeps_caption_when_figure_image_file_is_missing(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Missing Figure Asset Workspace",
    )
    workspace_id = workspace.workspace.workspace_id
    missing_sha256 = sha256(b"missing").hexdigest()
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[{"id": "paper-1", "title": "Figure Paper", "text": ""}],
            figures=[
                {
                    "document_id": "paper-1",
                    "figure_id": "fig-1",
                    "figure_order": 1,
                    "figure_label": "Fig. 1",
                    "caption_text": "Fig. 1. Microstructure after annealing.",
                    "page": 4,
                    "heading_path": "Results",
                    "image_path": (
                        f"{workspace_id}/objects/source/build-figure/figures/"
                        f"{missing_sha256}.png"
                    ),
                    "image_mime_type": "image/png",
                    "asset_sha256": missing_sha256,
                    "image_size_bytes": len(b"missing"),
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert "![Fig. 1]" not in payload["markdown"]
    assert "**Figure.** Fig. 1. Microstructure after annealing." in payload["markdown"]


async def test_document_markdown_service_keeps_caption_when_figure_image_is_missing(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Figure Caption Workspace")
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[{"id": "paper-1", "title": "Figure Paper", "text": ""}],
            figures=[
                {
                    "document_id": "paper-1",
                    "figure_id": "fig-1",
                    "figure_order": 1,
                    "figure_label": "Fig. 1",
                    "caption_text": "Fig. 1. Microstructure after annealing.",
                    "page": 4,
                    "heading_path": "Results",
                    "image_path": None,
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert "![Fig. 1]" not in payload["markdown"]
    assert "**Figure.** Fig. 1. Microstructure after annealing." in payload["markdown"]


async def test_document_markdown_service_falls_back_to_document_text(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Markdown Fallback Workspace",
    )
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": "paper-1",
                    "title": "",
                    "text": "Paragraph one.\n\nParagraph two.",
                }
            ]
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert payload["markdown"] == "Paragraph one.\n\nParagraph two."
    assert payload["warnings"] == ["block_structure_missing"]


async def test_document_markdown_service_filters_pdf_glyph_garbage(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Garbled Markdown Workspace",
    )
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": "paper-1",
                    "title": "Paper With Encoded Headers",
                    "text": "ignored when block structure is available",
                }
            ],
            blocks=[
                {
                    "document_id": "paper-1",
                    "block_id": "blk-heading",
                    "block_type": "heading",
                    "block_order": 1,
                    "heading_level": 1,
                    "text": "Introduction",
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-garbled-header",
                    "block_type": "paragraph",
                    "block_order": 2,
                    "text": "4DWHULDOV xFLHQFH c (QJLQHHULQJ E OiU iSiUG lnyfvf",
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-good",
                    "block_type": "paragraph",
                    "block_order": 3,
                    "heading_path": "Introduction",
                    "text": "Readable scientific content remains visible.",
                    "page": 1,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-garbled-footer",
                    "block_type": "paragraph",
                    "block_order": 4,
                    "text": "SOil,USOIt\x8b iSiU 9KH EXWKRUVK 3XEOLVKHG E\\ (OVHYLHU",
                    "page": 1,
                },
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert "Readable scientific content remains visible." in payload["markdown"]
    assert "4DWHULDOV" not in payload["markdown"]
    assert "SOil,USOIt" not in payload["markdown"]
    assert payload["warnings"] == ["garbled_text_blocks_skipped"]
    source_map = {item["artifact_id"]: item for item in payload["source_map"]}
    assert "blk-good" in source_map
    assert "blk-garbled-header" not in source_map


async def test_document_markdown_service_keeps_readable_block_with_replacement_glyph(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Readable Glyph Workspace")
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": "paper-1",
                    "title": "Readable Paper",
                    "text": "ignored when block structure is available",
                }
            ],
            blocks=[
                {
                    "document_id": "paper-1",
                    "block_id": "blk-conclusion-heading",
                    "block_type": "heading",
                    "block_order": 1,
                    "heading_level": 1,
                    "text": "4. Conclusion",
                    "page": 12,
                },
                {
                    "document_id": "paper-1",
                    "block_id": "blk-readable-conclusion",
                    "block_type": "list_item",
                    "block_order": 2,
                    "heading_path": "4. Conclusion",
                    "text": (
                        "\ufffd The  SLM  samples  processed  at  higher  scanning  "
                        "speed exhibited better densification, refined microstructure, "
                        "and excellent mechanical properties."
                    ),
                    "page": 12,
                },
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user",
    )

    assert "\ufffd" not in payload["markdown"]
    assert (
        "- The SLM samples processed at higher scanning speed exhibited better "
        "densification, refined microstructure, and excellent mechanical properties."
    ) in payload["markdown"]
    assert payload["warnings"] == []
    source_map = {item["artifact_id"]: item for item in payload["source_map"]}
    assert "blk-readable-conclusion" in source_map


async def test_document_markdown_service_uses_filename_for_display(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Stored Filename Workspace",
    )
    workspace_id = workspace.workspace.workspace_id
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    pdf = BytesIO()
    writer.write(pdf)
    uploaded = await source_import_service.add_document(
        workspace_id,
        "P001-Readable Paper.pdf",
        pdf.getvalue(),
        "application/pdf",
        user_id="local-user",
    )
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[
                {
                    "id": uploaded.document.document_id,
                    "title": uploaded.storage_key,
                    "text": "ignored when block structure is available",
                    "metadata": {
                        "source_path": uploaded.storage_key,
                        "source_parser": "docling",
                    },
                }
            ],
            blocks=[
                {
                    "document_id": uploaded.document.document_id,
                    "block_id": "blk-good",
                    "block_type": "paragraph",
                    "block_order": 1,
                    "text": "Readable paper body.",
                    "page": 1,
                }
            ],
        ),
    )

    payload = await markdown_service.get_document_markdown(
        workspace_id, uploaded.document.document_id, user_id="local-user",
    )

    assert payload["title"] == "P001-Readable Paper.pdf"
    assert payload["source_filename"] == "P001-Readable Paper.pdf"
    assert payload["markdown"].startswith("# P001-Readable Paper.pdf")
    assert uploaded.storage_key not in payload["markdown"]


async def test_markdown_only_reads_the_requested_paper(
    postgres_session_factory, workspace_files, object_store, monkeypatch,
):
    workspace = await workspace_service.create_workspace("Scoped reader")
    workspace_id = workspace.workspace.workspace_id
    repository = SourceRepository()
    await _store_source_documents(
        repository,
        workspace_id,
        build_source_documents(documents=[
            {"id": "paper-1", "title": "Heat treatment", "text": "Annealed sample."},
            {"id": "paper-2", "title": "Other study", "text": "Other sample."},
        ]),
    )
    monkeypatch.setattr(document_markdown_service, "SourceRepo", repository)
    read_documents = repository._read_documents
    reads = []

    async def scoped_read(workspace_id, document_ids=None, **kwargs):
        reads.append((workspace_id, document_ids))
        return await read_documents(workspace_id, document_ids, **kwargs)

    monkeypatch.setattr(repository, "_read_documents", scoped_read)
    payload = await document_markdown_service.get_document_markdown(
        workspace_id, "paper-1", user_id="local-user"
    )
    assert payload["document_id"] == "paper-1"
    assert payload["title"] == "Heat treatment"
    assert reads and set(reads) == {(workspace_id, ("paper-1",))}


async def test_document_markdown_service_reports_not_ready(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace(
        "Markdown Pending Workspace",
    )

    with pytest.raises(DocumentMarkdownNotReadyError):
        await markdown_service.get_document_markdown(
            workspace.workspace.workspace_id, "paper-1", user_id="local-user",
        )


async def test_document_markdown_service_reports_missing_document(
    tmp_path,
    *,
    postgres_session_factory,
    workspace_files,
    object_store,
):
    workspace_service, markdown_service = _build_markdown_service(
        tmp_path, postgres_session_factory=postgres_session_factory
    )
    workspace = await workspace_service.create_workspace("Markdown Missing Document")
    workspace_id = workspace.workspace.workspace_id
    await _store_source_documents(
        markdown_service.SourceRepo,
        workspace_id,
        build_source_documents(
            documents=[{"id": "paper-2", "title": "Other Paper", "text": "Text"}]
        ),
    )

    with pytest.raises(SourceDocumentNotFoundError):
        await markdown_service.get_document_markdown(
            workspace_id, "paper-1", user_id="local-user",
        )
