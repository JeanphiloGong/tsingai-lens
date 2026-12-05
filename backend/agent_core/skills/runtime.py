"""Runtime projection and tool entrypoint for system-managed Skills."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from pydantic import BaseModel, Field

from agent_core.domain.models import Operation
from agent_core.skills.catalog import SkillCatalog
from agent_core.skills.loader import SkillLoader
from agent_core.skills.models import SkillSnapshot
from agent_core.tools.registry import ToolExecutionContext, ToolSpec
from agent_core.domain.chat import ChatToolResult, ToolResultStatus


class LoadSkillArguments(BaseModel):
    name: str = Field(min_length=1, max_length=128)


def load_skill_spec(loader: SkillLoader) -> ToolSpec:
    async def execute(
        context: ToolExecutionContext,
        arguments: LoadSkillArguments,
    ) -> ChatToolResult:
        snapshot = await loader.load(arguments.name)
        return ChatToolResult(
            tool_call_id=context.tool_call_id or "load-skill",
            status=ToolResultStatus.SUCCEEDED,
            data={
                "name": snapshot.name,
                "version": snapshot.version,
                "description": snapshot.description,
                "digest": snapshot.digest,
            },
        )

    return ToolSpec(
        name="load_skill",
        description="Load one named installed Skill for the next model turn.",
        input_model=LoadSkillArguments,
        handler=execute,
    )


def skill_catalog_text(catalog: SkillCatalog) -> str:
    records = [
        {
            "name": spec.name,
            "version": spec.version,
            "description": spec.description,
        }
        for spec in catalog.specs
    ]
    return (
        "[AVAILABLE AGENT SKILLS]\n"
        "Use load_skill with a name when a guide is needed.\n"
        + json.dumps(records, ensure_ascii=False)
    )


def loaded_skill_names(operations: Iterable[Operation]) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for operation in operations:
        if operation.name != "load_skill" or operation.status != "succeeded":
            continue
        result = operation.result
        data = result.get("data") if isinstance(result, Mapping) else None
        name = data.get("name") if isinstance(data, Mapping) else None
        if isinstance(name, str) and name not in seen:
            seen.add(name)
            names.append(name)
    return tuple(names)


def restore_active_skill_texts(
    operations: Iterable[Operation],
    snapshots: Iterable[SkillSnapshot],
) -> tuple[str, ...]:
    loaded: dict[str, tuple[str, str]] = {}
    for operation in operations:
        if operation.name != "load_skill" or operation.status != "succeeded":
            continue
        result = operation.result
        data = result.get("data") if isinstance(result, Mapping) else None
        if not isinstance(data, Mapping):
            continue
        name = data.get("name")
        version = data.get("version")
        digest = data.get("digest")
        if isinstance(name, str) and isinstance(version, str) and isinstance(digest, str):
            loaded[name] = (version, digest)

    texts: list[str] = []
    for snapshot in snapshots:
        if loaded.get(snapshot.name) != (snapshot.version, snapshot.digest):
            raise ValueError("skill_snapshot_unavailable")
        texts.append(snapshot.text)
    if set(loaded) != {snapshot.name for snapshot in snapshots}:
        raise ValueError("skill_snapshot_unavailable")
    return tuple(texts)


__all__ = [
    "LoadSkillArguments",
    "load_skill_spec",
    "loaded_skill_names",
    "restore_active_skill_texts",
    "skill_catalog_text",
]
