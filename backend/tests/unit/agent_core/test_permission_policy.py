import pytest

from agent_core.runtime.permission_policy import resolve_permission


@pytest.mark.parametrize("mode", ["auto", "confirm", "read_only"])
def test_tools_without_approval_requirement_execute_in_every_mode(mode: str) -> None:
    decision = resolve_permission(mode, requires_approval=False)

    assert decision.decision == "execute"
    assert decision.basis == "scope_grant"
    assert decision.error_code is None


def test_auto_executes_a_tool_that_requires_approval() -> None:
    decision = resolve_permission("auto", requires_approval=True)

    assert decision.decision == "execute"
    assert decision.basis == "scope_grant"


def test_confirm_waits_for_user_approval() -> None:
    decision = resolve_permission("confirm", requires_approval=True)

    assert decision.decision == "approve"
    assert decision.basis == "scope_grant"


def test_read_only_denies_a_tool_that_requires_approval() -> None:
    decision = resolve_permission("read_only", requires_approval=True)

    assert decision.decision == "deny"
    assert decision.basis == "scope_grant"
    assert decision.error_code == "permission_denied"
