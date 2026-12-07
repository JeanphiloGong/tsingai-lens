"""Resolve a tool call against the Workspace permission snapshot."""

from dataclasses import dataclass
from typing import Literal


PermissionMode = Literal["auto", "confirm", "read_only"]
Decision = Literal["execute", "approve", "deny"]
DecisionBasis = Literal["scope_grant", "explicit", "registry"]


@dataclass(frozen=True)
class PermissionDecision:
    decision: Decision
    basis: DecisionBasis
    error_code: str | None = None


def resolve_permission(
    mode: PermissionMode,
    *,
    requires_approval: bool,
) -> PermissionDecision:
    if not requires_approval:
        return PermissionDecision("execute", "scope_grant")
    if mode == "read_only":
        return PermissionDecision("deny", "scope_grant", "permission_denied")
    if mode == "confirm":
        return PermissionDecision("approve", "scope_grant")
    return PermissionDecision("execute", "scope_grant")


__all__ = [
    "Decision",
    "DecisionBasis",
    "PermissionDecision",
    "PermissionMode",
    "resolve_permission",
]
