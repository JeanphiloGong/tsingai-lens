from __future__ import annotations

from typing import Final, Literal, TypeAlias


DocumentType: TypeAlias = Literal["experimental", "mixed", "review", "uncertain"]
DOC_TYPE_EXPERIMENTAL: Final[DocumentType] = "experimental"
DOC_TYPE_MIXED: Final[DocumentType] = "mixed"
DOC_TYPE_REVIEW: Final[DocumentType] = "review"
DOC_TYPE_UNCERTAIN: Final[DocumentType] = "uncertain"

EpistemicStatus: TypeAlias = Literal[
    "directly_observed",
    "normalized_from_evidence",
    "inferred_from_characterization",
    "inferred_with_low_confidence",
    "unresolved",
]
EPISTEMIC_DIRECTLY_OBSERVED: Final[EpistemicStatus] = "directly_observed"
EPISTEMIC_NORMALIZED_FROM_EVIDENCE: Final[EpistemicStatus] = "normalized_from_evidence"
EPISTEMIC_INFERRED_FROM_CHARACTERIZATION: Final[EpistemicStatus] = "inferred_from_characterization"
EPISTEMIC_INFERRED_WITH_LOW_CONFIDENCE: Final[EpistemicStatus] = "inferred_with_low_confidence"
EPISTEMIC_UNRESOLVED: Final[EpistemicStatus] = "unresolved"

TraceabilityStatus: TypeAlias = Literal["direct", "partial", "missing"]
TRACEABILITY_STATUS_DIRECT: Final[TraceabilityStatus] = "direct"
TRACEABILITY_STATUS_PARTIAL: Final[TraceabilityStatus] = "partial"
TRACEABILITY_STATUS_MISSING: Final[TraceabilityStatus] = "missing"
