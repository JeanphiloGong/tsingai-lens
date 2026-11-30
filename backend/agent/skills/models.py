"""Skill metadata and immutable Task snapshots."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SkillSpec:
    name: str
    version: str
    description: str
    relative_path: str


@dataclass(frozen=True)
class SkillSnapshot:
    name: str
    version: str
    description: str
    source_text: str
    text: str
    digest: str

    def to_checkpoint(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "source_text": self.source_text,
            "text": self.text,
            "digest": self.digest,
        }

    @classmethod
    def from_checkpoint(cls, value: object) -> "SkillSnapshot":
        if not isinstance(value, dict):
            raise ValueError("skill snapshot is invalid")
        fields = ("name", "version", "description", "source_text", "text", "digest")
        if any(not isinstance(value.get(field), str) for field in fields):
            raise ValueError("skill snapshot is invalid")
        snapshot = cls(*(value[field] for field in fields))
        if hashlib.sha256(snapshot.source_text.encode("utf-8")).hexdigest() != snapshot.digest:
            raise ValueError("skill snapshot digest mismatch")
        marker = "\n---\n"
        if not snapshot.source_text.startswith("---\n") or marker not in snapshot.source_text:
            raise ValueError("skill snapshot source is invalid")
        body = snapshot.source_text[snapshot.source_text.index(marker) + len(marker):]
        if body != snapshot.text:
            raise ValueError("skill snapshot body mismatch")
        return snapshot
