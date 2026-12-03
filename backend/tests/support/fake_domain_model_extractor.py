from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from types import SimpleNamespace

from document.application.profile_extraction import DocumentProfileModelOutput
from application.core.objectives.discovery.paper_understanding.paper_map_outputs import (
    ExperimentalPaperMapModelOutput,
    ReviewPaperMapModelOutput,
)
from application.core.objectives.discovery.paper_understanding.paper_map_results import (
    StructuredPaperResearchMap,
)
from tests.support.objective_extractor import paper_research_map_scope_outputs

_PROPERTY_HINTS = (
    ("yield strength", "yield_strength"),
    ("tensile strength", "tensile_strength"),
    ("flexural strength", "flexural_strength"),
    ("fatigue life", "fatigue_life"),
    ("retention", "retention"),
    ("hardness", "hardness"),
    ("conductivity", "conductivity"),
    ("modulus", "modulus"),
    ("elongation", "elongation"),
    ("strength", "strength"),
)
_FLOAT_PATTERN = re.compile(r"[-+]?\d+(?:\.\d+)?")
_TEMP_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(?:c|°c)\b", re.IGNORECASE)
_TIME_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|min|mins|minute|minutes|s|sec|secs)\b",
    re.IGNORECASE,
)
_ATM_PATTERN = re.compile(r"\b(?:under|in)\s+(air|argon|ar|nitrogen|n2|vacuum)\b", re.IGNORECASE)


def _input_payload(user_prompt: str) -> dict[str, Any]:
    marker = "Input JSON:\n"
    marker_position = user_prompt.find(marker)
    if marker_position < 0:
        return {}
    payload_start = marker_position + len(marker)
    payload, _ = json.JSONDecoder().raw_decode(user_prompt[payload_start:])
    return payload if isinstance(payload, dict) else {}


class FakeDomainModelExtractor:
    """Deterministic test double for document triage and Objective analysis."""

    model = "deterministic-domain-test-model"

    def __init__(self) -> None:
        self.client = SimpleNamespace(close=lambda: None)

    def estimate_prompt_tokens(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
    ) -> int:
        del system_prompt, user_prompt, response_model
        return 0

    def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        postprocess_response: Callable[[Any], Any | None] | None = None,
        **_options: Any,
    ) -> Any:
        del system_prompt
        if _options.get("before_request") is not None:
            _options["before_request"]()
        payload = _input_payload(user_prompt)
        if response_model is ExperimentalPaperMapModelOutput:
            skim = self.extract(payload)
            response = ExperimentalPaperMapModelOutput.model_validate(
                skim.model_dump(exclude={"review_synthesis"})
            )
        elif response_model is ReviewPaperMapModelOutput:
            response = ReviewPaperMapModelOutput(
                evidence_density="low",
                confidence=0.72,
            )
        elif response_model is StructuredPaperResearchMap:
            response = self.extract(payload)
        else:
            raise TypeError(
                f"unsupported fake structured response: {response_model.__name__}"
            )
        if postprocess_response is not None:
            validated = postprocess_response(response)
            if validated is not None:
                response = validated
        return response

    def extract_document_profile(self, payload: dict[str, Any]) -> DocumentProfileModelOutput:
        title = str(payload.get("title") or "").strip()
        source_filename = str(payload.get("source_filename") or "").strip()
        lead_text = str(payload.get("abstract_or_lead_text") or "")
        headings = payload.get("headings") if isinstance(payload.get("headings"), list) else []

        heading_text = " ".join(str(item) for item in headings)
        combined_text = " ".join(part for part in (title, source_filename, heading_text, lead_text) if part)
        lowered_text = combined_text.lower()

        review_hits = sum(
            marker in lowered_text
            for marker in (
                "review",
                "overview",
                "survey",
                "recent advances",
                "progress in",
            )
        )
        methods_hits = sum(
            marker in lowered_text
            for marker in (
                "experimental",
                "materials and methods",
                "method",
                "methods",
                "experiment",
            )
        )
        characterization_hits = sum(
            marker in lowered_text
            for marker in (
                "characterization",
                "xrd",
                "sem",
                "tem",
                "xps",
                "ftir",
                "raman",
            )
        )
        procedural_hits = sum(
            marker in lowered_text
            for marker in (
                "mixed",
                "stir",
                "anneal",
                "annealed",
                "dried",
                "fabricated",
                "prepared",
                "sintered",
            )
        )
        results_hits = (
            len(_TEMP_PATTERN.findall(combined_text))
            + len(_TIME_PATTERN.findall(combined_text))
            + sum(
                marker in lowered_text
                for marker in ("mpa", "gpa", "%", "w/mk", "conductivity", "strength")
            )
        )

        experimental_score = (
            methods_hits + characterization_hits + procedural_hits + results_hits
        )

        if review_hits and experimental_score >= 3:
            doc_type = "mixed"
        elif review_hits:
            doc_type = "review"
        elif experimental_score >= 5:
            doc_type = "experimental"
        elif experimental_score >= 2:
            doc_type = "experimental"
        else:
            doc_type = "uncertain"

        return DocumentProfileModelOutput(
            doc_type=doc_type,
            description=(
                "Experimental materials study."
                if doc_type == "experimental"
                else "Review of materials research."
                if doc_type == "review"
                else "Document type is uncertain."
            ),
        )

    def extract(self, payload: dict[str, Any], *, before_request=None) -> StructuredPaperResearchMap:
        if before_request is not None:
            before_request()
        title = str(payload.get("title") or "").strip()
        profile_hint = (
            payload.get("profile_hint")
            if isinstance(payload.get("profile_hint"), dict)
            else {}
        )
        headings = payload.get("headings") if isinstance(payload.get("headings"), list) else []
        text_preview = str(payload.get("text_preview") or "")
        table_text = " ".join(
            str(item.get("caption_text") or "")
            for item in payload.get("table_captions", [])
            if isinstance(item, dict)
        )
        figure_text = " ".join(
            str(item.get("caption_text") or "")
            for item in payload.get("figure_captions", [])
            if isinstance(item, dict)
        )
        combined_text = " ".join(
            part
            for part in (
                title,
                " ".join(str(item) for item in headings),
                text_preview,
                table_text,
                figure_text,
            )
            if part
        )
        lowered_text = combined_text.lower()

        material_system = self._infer_material_system(title, combined_text)
        material_family = material_system.get("family")
        candidate_materials = (
            []
            if material_family == "unspecified material system"
            else [str(material_family)]
        )
        candidate_processes: list[str] = []
        if any(token in lowered_text for token in ("lpbf", "slm", "laser powder bed fusion")):
            candidate_processes.append("LPBF")
        if any(token in lowered_text for token in ("anneal", "heat treatment", "heated")):
            candidate_processes.append("heat treatment")
        if "mixed" in lowered_text or "stirred" in lowered_text:
            candidate_processes.append("mixing")

        candidate_properties = []
        property_name = self._infer_property(combined_text)
        if property_name:
            candidate_properties.append(property_name)
        changed_variables = []
        if self._extract_process_context(combined_text).get("temperatures_c"):
            changed_variables.append("temperature")
        if self._extract_process_context(combined_text).get("durations"):
            changed_variables.append("duration")
        if "anneal" in lowered_text:
            changed_variables.append("annealing")

        variables = changed_variables or candidate_processes or ["processing"]
        studies = []
        if candidate_materials and candidate_properties:
            studies.append(
                {
                    "experiment_label": "inferred primary study",
                    "design_type": "experimental",
                    "claim_scope": "current_work",
                    "material_scope": candidate_materials,
                    "process_context": candidate_processes,
                    "relationships": [
                        {
                            "varied_factors": variables,
                            "outcome": outcome,
                            "confidence": 0.86,
                        }
                        for outcome in candidate_properties
                    ],
                    "confidence": 0.86,
                }
            )

        doc_role = str(profile_hint.get("role_hint") or "").strip() or "uncertain"
        if doc_role not in {"experimental", "review", "mixed", "uncertain"}:
            doc_role = "uncertain"
        evidence_density = (
            "high"
            if studies
            else "medium" if candidate_materials or candidate_properties else "low"
        )
        return StructuredPaperResearchMap(
            doc_role=doc_role,
            **paper_research_map_scope_outputs(
                payload,
                studies,
            ),
            unresolved_signals=[],
            evidence_density=evidence_density,
            confidence=0.86 if studies else 0.62,
            warnings=[] if studies else ["objective_uncertain"],
        )
