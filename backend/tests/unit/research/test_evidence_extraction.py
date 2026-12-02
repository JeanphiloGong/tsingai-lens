from __future__ import annotations

import asyncio

import pytest

from agent_core.tools.registry import ToolExecutionContext
from application.core.objectives.analysis.source_extraction import (
    EvidenceExtractionsModelOutput,
)
from domain.chat import ToolResultStatus
from exceptions import RequestInvalidException
from research.agent.capabilities.evidence_extraction import (
    EvidenceExtractionRequest,
    ProposeEvidenceExtractionCapability,
)
from research.application.experiment_evidence_service import (
    _evidence_batches,
    _evidence_record,
    _source_reads,
)


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(
        user_id="owner",
        workspace_id="workspace",
        task_id="task-evidence",
        operation_id="operation-evidence",
        tool_call_id="tool-evidence",
    )


def test_capability_requires_source_labels() -> None:
    async def check() -> None:
        result = await ProposeEvidenceExtractionCapability().execute(
            _context(),
            EvidenceExtractionRequest(source_labels={}, extraction={}),
        )
        assert result.status is ToolResultStatus.FAILED
        assert result.error_code == "evidence_source_attribution_missing"

    asyncio.run(check())


def test_evidence_operation_is_parsed_as_existing_model_output() -> None:
    checkpoint = {
        "operations": [
            {
                "name": "propose_evidence_extraction",
                "status": "succeeded",
                "result": {
                    "data": {
                        "source_labels": {
                            "methods": {
                                "source_kind": "text_window",
                                "source_ref": "methods-1",
                            }
                        },
                        "extraction": {
                            "extractions": [
                                {
                                    "evidence_role": "direct_result",
                                    "changed_variables": [
                                        {
                                            "name": "laser power",
                                            "baseline_value": 100,
                                            "target_value": 200,
                                        }
                                    ],
                                    "comparison": {
                                        "baseline_label": "A",
                                        "target_label": "B",
                                        "axis_names": ["laser power"],
                                        "comparable": True,
                                    },
                                    "reported_result": {
                                        "outcome": "porosity",
                                        "result_text": "Porosity decreased.",
                                        "direction": "decrease",
                                    },
                                    "attribution_scope": "isolated_effect",
                                    "resolution_status": "resolved",
                                    "confidence": 0.9,
                                }
                            ]
                        },
                    }
                },
            }
        ]
    }

    batches = _evidence_batches(checkpoint)
    assert len(batches) == 1
    output, labels = batches[0]
    assert isinstance(output, EvidenceExtractionsModelOutput)
    assert labels["methods"]["source_ref"] == "methods-1"


def test_evidence_operation_rejects_malformed_source_locator() -> None:
    with pytest.raises(RequestInvalidException):
        _evidence_batches(
            {
                "operations": [
                    {
                        "name": "propose_evidence_extraction",
                        "status": "succeeded",
                        "result": {
                            "data": {
                                "source_labels": {"methods": "methods-1"},
                                "extraction": {"extractions": []},
                            }
                        },
                    }
                ]
            }
        )


def test_evidence_record_binds_source_and_task_provenance() -> None:
    output = EvidenceExtractionsModelOutput.model_validate(
        {
            "extractions": [
                {
                    "evidence_role": "direct_result",
                    "changed_variables": [
                        {
                            "name": "laser power",
                            "baseline_value": 100,
                            "target_value": 200,
                        }
                    ],
                    "comparison": {
                        "baseline_label": "A",
                        "target_label": "B",
                        "axis_names": ["laser power"],
                        "comparable": True,
                    },
                    "reported_result": {
                        "outcome": "porosity",
                        "result_text": "Porosity decreased.",
                        "direction": "decrease",
                    },
                    "attribution_scope": "isolated_effect",
                    "resolution_status": "resolved",
                    "confidence": 0.9,
                }
            ]
        }
    ).extractions[0]
    record = _evidence_record(
        output=output,
        source={
            "workspace_id": "workspace",
            "document_id": "paper-a",
            "source_kind": "text_window",
            "source_ref": "methods-1",
            "content": "Laser power was varied from 100 to 200 W.",
        },
        objective_id="objective-1",
        analysis_version=1,
        user_id="owner",
        tool_call_id="task-evidence",
        position=1,
        related_sources=(),
    )
    assert record.origin == "agent_authored"
    assert record.source_ref == "methods-1"
    assert record.created_by_tool_call_id == "task-evidence"


def test_source_reads_keep_only_complete_canonical_results() -> None:
    reads = _source_reads(
        {
            "operations": [
                {
                    "name": "read_source",
                    "status": "succeeded",
                    "result": {
                        "data": {
                            "document_id": "paper-a",
                            "source_kind": "text_window",
                            "source_ref": "methods-1",
                            "source_version": "fp-a",
                            "content": "partial",
                            "next_offset": 12,
                        }
                    },
                },
                {
                    "name": "inspect_document_sources",
                    "status": "succeeded",
                    "result": {
                        "data": {
                            "document": {"document_id": "paper-a"},
                            "source_version": "fp-a",
                            "sources": [
                                {
                                    "source_kind": "text_window",
                                    "source_ref": "results-1",
                                    "content": "Porosity decreased.",
                                    "content_truncated": False,
                                }
                            ],
                        }
                    },
                },
                {
                    "name": "inspect_table",
                    "status": "succeeded",
                    "result": {
                        "data": {
                            "document_id": "paper-a",
                            "table_ref": "table-1",
                            "complete_table": True,
                            "table_markdown": "| power | porosity |",
                            "source_version": "fp-a",
                        }
                    },
                },
            ]
        },
        document_ids=("paper-a",),
    )

    assert set(reads) == {
        ("paper-a", "text_window", "results-1"),
        ("paper-a", "table", "table-1"),
    }
    assert reads[("paper-a", "table", "table-1")]["content"] == "| power | porosity |"
