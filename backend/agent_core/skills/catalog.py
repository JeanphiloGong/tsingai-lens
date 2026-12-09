"""Trusted, application-owned Skill catalog."""

from __future__ import annotations

from collections.abc import Iterable

from agent_core.skills.models import SkillSpec


class SkillNotFound(LookupError):
    pass


class SkillCatalog:
    def __init__(self, specs: Iterable[SkillSpec] = ()) -> None:
        self._specs: dict[str, SkillSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: SkillSpec) -> None:
        name = spec.name.strip()
        if not name or name != spec.name:
            raise ValueError("skill name must be non-empty and trimmed")
        if name in self._specs:
            raise ValueError(f"duplicate skill: {name}")
        self._specs[name] = spec

    def get(self, name: str) -> SkillSpec:
        try:
            return self._specs[name.strip()]
        except KeyError as exc:
            raise SkillNotFound(name) from exc

    @property
    def specs(self) -> tuple[SkillSpec, ...]:
        return tuple(self._specs.values())


def system_catalog() -> SkillCatalog:
    return SkillCatalog((
        SkillSpec(
            name="source-reading",
            version="1",
            description="Read Methods and Results Sources before comparing papers.",
            relative_path="source-reading/SKILL.md",
        ),
    ))
