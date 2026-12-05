"""Conversation title rules shared by persistence and application boundaries."""

from __future__ import annotations


def title_from_question(value: str) -> str:
    """Create the immediate navigation title used before model title generation."""

    lines = value.strip().splitlines()
    first_line = lines[0].strip() if lines else ""
    if len(first_line) <= 160:
        return first_line
    return first_line[:157].rstrip() + "..."


__all__ = ["title_from_question"]
