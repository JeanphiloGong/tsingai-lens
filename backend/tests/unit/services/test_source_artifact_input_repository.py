from __future__ import annotations

from document.domain.source import (
    SourceBlock,
    SourceDocument,
    SourceTable,
    SourceTableCell,
    SourceTableRow,
    SourceTextUnit,
    assemble_source_documents,
)
from document.application import artifact_input_service
import pytest

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _SourceRepository:
    def __init__(
        self,
        documents: tuple[SourceDocument, ...],
    ) -> None:
        self.documents = documents

    async def read_workspace_documents(
        self,
        workspace_id: str,
    ) -> tuple[SourceDocument, ...]:
        return self.documents

async def test_artifact_input_service_uses_explicit_source_repository():
    repository = _SourceRepository(
        assemble_source_documents(
            documents=(
                SourceDocument(
                    document_id="doc-1",
                    document_order=0,
                    title="Paper",
                    text="Methods",
                ),
            ),
            text_units=(
                SourceTextUnit(
                    text_unit_id="tu-1",
                    text_unit_order=0,
                    text="Methods",
                    n_tokens=3,
                    document_ids=("doc-1",),
                ),
            ),
            blocks=(
                SourceBlock(
                    block_id="blk-1",
                    document_id="doc-1",
                    block_type="heading",
                    text="Methods",
                    block_order=1,
                    text_unit_ids=("tu-1",),
                    heading_path="Methods",
                    heading_level=1,
                ),
            ),
            tables=(
                SourceTable(
                    table_id="tbl-1",
                    document_id="doc-1",
                    table_order=1,
                    caption_text="Table 1",
                    caption_block_id=None,
                    page=1,
                    heading_path="Methods",
                    column_headers=("Sample", "Value"),
                    table_matrix=(("Sample", "Value"), ("A", "1")),
                ),
            ),
            table_rows=(
                SourceTableRow(
                    row_id="row-1",
                    document_id="doc-1",
                    table_id="tbl-1",
                    row_index=1,
                    row_text="A | 1",
                ),
            ),
            table_cells=(
                SourceTableCell(
                    cell_id="cell-1",
                    document_id="doc-1",
                    table_id="tbl-1",
                    row_index=1,
                    col_index=1,
                    cell_text="1",
                    header_path="Value",
                ),
            ),
        ),
    )
    documents, text_units = await artifact_input_service.load_workspace_inputs(
        "col_source", repository
    )
    blocks = await artifact_input_service.load_blocks_artifact("col_source", repository)
    tables = await artifact_input_service.load_tables_artifact("col_source", repository)
    table_rows = await artifact_input_service.load_table_rows_artifact(
        "col_source", repository
    )
    table_cells = await artifact_input_service.load_table_cells_artifact(
        "col_source", repository
    )

    assert documents[0]["id"] == "doc-1"
    assert text_units is not None
    assert text_units[0]["id"] == "tu-1"
    assert blocks[0]["block_id"] == "blk-1"
    assert tables[0]["table_matrix"] == [["Sample", "Value"], ["A", "1"]]
    assert table_rows[0]["row_text"] == "A | 1"
    assert table_cells[0]["header_path"] == "Value"
