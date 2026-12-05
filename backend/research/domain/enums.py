from __future__ import annotations

from typing import Final, Literal, TypeAlias


ComparabilityStatus: TypeAlias = Literal[
    "comparable",
    "limited",
    "insufficient",
    "not_comparable",
]
COMPARABILITY_STATUS_COMPARABLE: Final[ComparabilityStatus] = "comparable"
COMPARABILITY_STATUS_LIMITED: Final[ComparabilityStatus] = "limited"
COMPARABILITY_STATUS_INSUFFICIENT: Final[ComparabilityStatus] = "insufficient"
COMPARABILITY_STATUS_NOT_COMPARABLE: Final[ComparabilityStatus] = "not_comparable"
