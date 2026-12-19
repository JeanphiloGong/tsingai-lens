from pathlib import Path

import pytest

from research.agent.registry import research_registry
from agent_core.domain.models import Operation
from agent_core.skills.catalog import SkillCatalog
from agent_core.skills.loader import SkillLoader
from agent_core.skills.models import SkillSnapshot, SkillSpec
from agent_core.skills.runtime import (
    LoadSkillArguments,
    loaded_skill_names,
    load_skill_spec,
    restore_active_skill_texts,
    skill_catalog_text,
)
from agent_core.tools.registry import ToolExecutionContext
from agent_core.domain.chat import ToolResultStatus


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _catalog() -> SkillCatalog:
    return SkillCatalog((SkillSpec(
        name="source-reading",
        version="1",
        description="Read Sources.",
        relative_path="source-reading/SKILL.md",
    ),))


def test_catalog_text_exposes_metadata_without_skill_body():
    text = skill_catalog_text(_catalog())
    assert "source-reading" in text
    assert "Read Sources." in text
    assert "SKILL.md" not in text


def test_research_registry_registers_load_skill_alongside_business_tools():
    assert research_registry.get("load_skill") is not None
    assert research_registry.get("read_source") is not None
    assert research_registry.get("update_execution_plan") is not None


def test_loaded_skill_names_uses_successful_operations_once():
    operation = Operation(
        operation_id="op-1",
        task_id="task-1",
        name="load_skill",
        arguments_digest="a" * 64,
        status="succeeded",
        result={"data": {"name": "source-reading"}},
    )
    failed = Operation(
        operation_id="op-2",
        task_id="task-1",
        name="load_skill",
        arguments_digest="b" * 64,
        status="failed",
        result={"data": {"name": "other"}},
    )
    assert loaded_skill_names((operation, operation, failed)) == ("source-reading",)


def test_restore_active_skill_texts_requires_operation_snapshot_match():
    operation = Operation(
        operation_id="op-1",
        task_id="task-1",
        name="load_skill",
        arguments_digest="a" * 64,
        status="succeeded",
        result={"data": {
            "name": "source-reading",
            "version": "1",
            "digest": "digest-2",
        }},
    )
    snapshot = SkillSpec(
        name="source-reading",
        version="1",
        description="Read Sources.",
        relative_path="source-reading/SKILL.md",
    )
    skill = SkillSnapshot(
        name=snapshot.name,
        version=snapshot.version,
        description=snapshot.description,
        source_text="---\nname: source-reading\n---\n\nRead Sources.",
        text="\nRead Sources.",
        digest="digest-1",
    )
    with pytest.raises(ValueError, match="skill_snapshot_unavailable"):
        restore_active_skill_texts((operation,), (skill,))


async def test_load_skill_spec_returns_only_snapshot_metadata(tmp_path: Path):
    skill_path = tmp_path / "source-reading" / "SKILL.md"
    skill_path.parent.mkdir()
    skill_path.write_text(
        "---\nname: source-reading\nversion: '1'\n"
        "description: Read Sources.\n---\n\nRead Methods.\n",
        encoding="utf-8",
    )
    loader = SkillLoader(root=tmp_path, catalog=_catalog())
    spec = load_skill_spec(loader)

    result = await spec.handler(
        ToolExecutionContext(
            user_id="user-1",
            workspace_id="workspace-1",
            task_id="task-1",
            operation_id="operation-1",
            tool_call_id="call-1",
        ),
        LoadSkillArguments(name="source-reading"),
    )

    assert result.status is ToolResultStatus.SUCCEEDED
    assert result.data["name"] == "source-reading"
    assert result.data["version"] == "1"
    assert result.data["description"] == "Read Sources."
    assert len(result.data["digest"]) == 64
    assert "text" not in result.data
