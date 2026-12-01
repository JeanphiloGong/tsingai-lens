"""Shared Skill catalog and loader used by Agent composition roots."""

from pathlib import Path

from agent_core.skills.catalog import SkillCatalog, system_catalog
from agent_core.skills.loader import SkillLoader


skill_catalog: SkillCatalog = system_catalog()
skill_root = Path(__file__).resolve().parent
skill_loader = SkillLoader(root=skill_root, catalog=skill_catalog)


__all__ = ["skill_catalog", "skill_loader"]
