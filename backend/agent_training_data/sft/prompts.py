"""Versioned SFT annotation prompt and evidence payload construction."""

from __future__ import annotations

import json

ANNOTATION_PROMPT_VERSION = "sft-annotation-v1"
ANNOTATION_SYSTEM_PROMPT = """You analyze one completed agent answer for SFT curation.
Return JSON only with this schema:
{
  "satisfaction": "strongly_positive | positive | neutral | negative | strongly_negative | unknown",
  "task_family": "string",
  "task_tags": ["applicable behavior tags"],
  "confidence": 0.0,
  "evidence_refs": ["exact evidence keys"],
  "reason": "short grounded explanation"
}

Use only the supplied request, visible messages, tool evidence, citations, and explicit Feedback.
Use unknown satisfaction when there is no explicit Feedback or reliable conversational evidence.
Do not infer satisfaction from the absence of negative Feedback. Do not claim that this result
proves the underlying scientific answer is true. Use only exact top-level evidence keys in
evidence_refs. Always include at least one evidence_refs entry. Use messages when the visible
messages are the basis for the classification, and use feedback when explicit Feedback is the
basis. Keep reason concise and grounded in observable input.
"""


def build_annotation_prompt(
    candidate: dict, feedback: tuple[dict, ...]
) -> str:
    return (
        "CANDIDATE\n"
        + json.dumps(candidate, ensure_ascii=False, sort_keys=True)
        + "\nFEEDBACK\n"
        + json.dumps(feedback, ensure_ascii=False, sort_keys=True)
    )
