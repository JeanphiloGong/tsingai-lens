"""Checkpoint helpers for Skill snapshots."""

from __future__ import annotations

from collections.abc import Iterable

from agent_core.skills.models import SkillSnapshot


def snapshots_to_checkpoint(
    snapshots: Iterable[SkillSnapshot],
) -> list[dict[str, str]]:
    return [snapshot.to_checkpoint() for snapshot in snapshots]


def snapshots_from_checkpoint(value: object) -> tuple[SkillSnapshot, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("skill snapshots are invalid")
    return tuple(SkillSnapshot.from_checkpoint(item) for item in value)
