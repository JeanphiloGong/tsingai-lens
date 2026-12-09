"""Provider-independent citation value objects."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerCitation:
    offset: int
    document_id: str
    source_ref: str
    source_kind: str
    document_title: str
    page: int | str | None
    heading_path: str | None
    caption: str | None
    figure_label: str | None


__all__ = ["AnswerCitation"]
