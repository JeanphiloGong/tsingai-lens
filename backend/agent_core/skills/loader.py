"""Load and verify system-owned Skill documents."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import anyio
import yaml

from agent_core.skills.catalog import SkillCatalog
from agent_core.skills.models import SkillSnapshot


class SkillLoadError(ValueError):
    pass


_MAX_SKILL_BYTES = 256 * 1024


def parse_skill_document(raw: bytes) -> tuple[dict[str, Any], str, str]:
    try:
        source_text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillLoadError("skill_invalid_encoding") from exc
    if not source_text.startswith("---\n"):
        raise SkillLoadError("skill_frontmatter_missing")
    marker = "\n---\n"
    end = source_text.find(marker, 4)
    if end < 0:
        raise SkillLoadError("skill_frontmatter_missing")
    try:
        metadata = yaml.safe_load(source_text[4:end])
    except yaml.YAMLError as exc:
        raise SkillLoadError("skill_frontmatter_invalid") from exc
    body = source_text[end + len(marker):]
    if not isinstance(metadata, dict) or not body.strip():
        raise SkillLoadError("skill_invalid")
    for key in ("name", "version", "description"):
        if not isinstance(metadata.get(key), str) or not metadata[key].strip():
            raise SkillLoadError("skill_metadata_invalid")
    return metadata, source_text, body


class SkillLoader:
    def __init__(self, *, root: Path, catalog: SkillCatalog) -> None:
        self.root = root.resolve()
        self.catalog = catalog

    async def load(self, name: str) -> SkillSnapshot:
        spec = self.catalog.get(name)
        path = (self.root / Path(spec.relative_path)).resolve()
        if self.root not in path.parents:
            raise SkillLoadError("skill_path_invalid")
        raw = await anyio.Path(path).read_bytes()
        if len(raw) > _MAX_SKILL_BYTES:
            raise SkillLoadError("skill_too_large")
        metadata, source_text, body = parse_skill_document(raw)
        if (
            metadata["name"] != spec.name
            or metadata["version"] != spec.version
            or metadata["description"] != spec.description
        ):
            raise SkillLoadError("skill_catalog_mismatch")
        return SkillSnapshot(
            name=spec.name,
            version=spec.version,
            description=spec.description,
            source_text=source_text,
            text=body,
            digest=hashlib.sha256(raw).hexdigest(),
        )
