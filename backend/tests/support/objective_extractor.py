from __future__ import annotations

from typing import Any

from document.application.profile_extraction import DocumentProfileModelOutput
from application.core.objectives.discovery.paper_understanding.paper_map_results import (
    StructuredPaperResearchMap,
)


def source_unit_ids_from_payload(payload: dict[str, Any]) -> list[str]:
    source_unit_ids: list[str] = []
    for unit in payload.get("source_units") or ():
        if not isinstance(unit, dict):
            continue
        source_unit_id = str(unit.get("source_unit_id") or "").strip()
        if source_unit_id and source_unit_id not in source_unit_ids:
            source_unit_ids.append(source_unit_id)
    return source_unit_ids[:12]


def studies_with_source_units(
    payload: dict[str, Any],
    studies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    source_unit_ids = source_unit_ids_from_payload(payload)
    if not source_unit_ids:
        return []
    return [
        {
            **study,
            "relationships": [
                {**relationship, "source_unit_ids": source_unit_ids}
                for relationship in study.get("relationships") or ()
            ],
        }
        for study in studies
    ]


def paper_research_map_scope_outputs(
    payload: dict[str, Any],
    studies: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    return {"studies": studies_with_source_units(payload, studies)}


class FakeObjectiveExtractor:
    def __init__(self) -> None:
        self.skim_payloads: list[dict[str, Any]] = []
        self.frame_payloads: list[dict[str, Any]] = []
        self.unit_payloads: list[dict[str, Any]] = []

    def estimate_prompt_tokens(
        self,
        payload: dict[str, Any] | None = None,
        **_: Any,
    ) -> int:
        return 0

    def extract_document_profile(
        self,
        payload: dict[str, Any],
    ) -> DocumentProfileModelOutput:
        title = str(payload.get("title") or "")
        return DocumentProfileModelOutput(
            doc_type="review" if "Review" in title else "experimental",
            description="Review of materials research." if "Review" in title else "Experimental materials study.",
        )

    def extract(self, payload: dict[str, Any], *, before_request=None) -> StructuredPaperResearchMap:
        if before_request is not None:
            before_request()
        self.skim_payloads.append(payload)
        title = str(payload.get("title") or "")
        if "Review" in title:
            return StructuredPaperResearchMap(
                doc_role="review",
                studies=[],
                unresolved_signals=[],
                evidence_density="low",
                confidence=0.72,
                warnings=[],
            )
        studies = studies_with_source_units(
            payload,
            [
                    {
                        "experiment_label": "LPBF heat-treatment study",
                        "design_type": "experimental",
                        "claim_scope": "current_work",
                        "material_scope": ["316L stainless steel"],
                        "process_context": ["LPBF", "heat treatment"],
                        "relationships": [
                            {
                                "varied_factors": ["heat treatment temperature"],
                                "outcome": "corrosion current density",
                                "confidence": 0.91,
                            }
                        ],
                        "confidence": 0.91,
                    }
            ],
        )
        return StructuredPaperResearchMap(
            doc_role="experimental",
            studies=studies,
            unresolved_signals=[],
            evidence_density="high",
            confidence=0.91,
            warnings=[],
        )
