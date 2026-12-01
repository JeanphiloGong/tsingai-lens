from pathlib import Path
import hashlib

import pytest

from agent_core.skills.catalog import SkillCatalog, SkillNotFound
from agent_core.skills.loader import SkillLoadError, SkillLoader
from agent_core.skills.models import SkillSnapshot, SkillSpec
from agent_core.skills.snapshots import snapshots_from_checkpoint, snapshots_to_checkpoint


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _catalog(relative_path: str = "source-reading/SKILL.md") -> SkillCatalog:
    return SkillCatalog((SkillSpec(
        name="source-reading",
        version="1",
        description="Read Sources.",
        relative_path=relative_path,
    ),))


async def test_loader_validates_catalog_and_preserves_source_bytes(tmp_path: Path):
    source = "---\nname: source-reading\nversion: '1'\ndescription: Read Sources.\n---\n\nRead Methods.\n"
    path = tmp_path / "source-reading" / "SKILL.md"
    path.parent.mkdir()
    path.write_text(source, encoding="utf-8")

    snapshot = await SkillLoader(root=tmp_path, catalog=_catalog()).load("source-reading")

    assert snapshot.text == "\nRead Methods.\n"
    assert snapshot.source_text == source
    assert len(snapshot.digest) == 64
    assert SkillSnapshot.from_checkpoint(snapshot.to_checkpoint()) == snapshot


async def test_loader_rejects_unknown_and_unsafe_paths(tmp_path: Path):
    with pytest.raises(SkillNotFound):
        await SkillLoader(root=tmp_path, catalog=_catalog()).load("missing")

    unsafe = SkillLoader(root=tmp_path, catalog=_catalog("../outside/SKILL.md"))
    with pytest.raises(SkillLoadError, match="skill_path_invalid"):
        await unsafe.load("source-reading")


async def test_loader_rejects_catalog_mismatch_and_invalid_snapshot(tmp_path: Path):
    path = tmp_path / "source-reading" / "SKILL.md"
    path.parent.mkdir()
    path.write_text(
        "---\nname: source-reading\nversion: '2'\ndescription: Read Sources.\n---\n\nRead.\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillLoadError, match="skill_catalog_mismatch"):
        await SkillLoader(root=tmp_path, catalog=_catalog()).load("source-reading")

    with pytest.raises(ValueError, match="digest mismatch"):
        SkillSnapshot.from_checkpoint({
            "name": "source-reading",
            "version": "1",
            "description": "Read Sources.",
            "source_text": "---\n---\nbody",
            "text": "body",
            "digest": "0" * 64,
        })


def test_snapshot_list_helpers_round_trip():
    source_text = "---\n---\nRead.\n"
    snapshot = SkillSnapshot(
        name="source-reading",
        version="1",
        description="Read Sources.",
        source_text=source_text,
        text="Read.\n",
        digest=hashlib.sha256(source_text.encode()).hexdigest(),
    )

    assert snapshots_from_checkpoint(snapshots_to_checkpoint((snapshot,))) == (snapshot,)
