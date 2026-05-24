"""Typed models for skills, sources, invocations, and usage stats."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceKind = Literal["user", "plugin", "project", "pack", "unknown"]


class Source(BaseModel):
    """Where a skill was discovered."""

    model_config = ConfigDict(frozen=True)

    kind: SourceKind
    label: str
    root: Path


class Skill(BaseModel):
    """A parsed SKILL.md plus everything we know about it."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    description: str
    source: Source
    path: Path
    allowed_tools: list[str] = Field(default_factory=list)
    trigger_text: str = ""
    body_preview: str = ""
    content_hash: str = ""

    @property
    def search_text(self) -> str:
        return f"{self.name}\n{self.description}\n{self.trigger_text}"


class Invocation(BaseModel):
    """One historical Skill tool call observed in a transcript."""

    skill_name: str
    skill_id: str | None = None
    session_id: str
    project: str
    ts: datetime
    args_preview: str | None = None


class UsageStats(BaseModel):
    """Aggregated usage for a single skill."""

    skill_id: str
    total: int = 0
    last_7d: int = 0
    last_30d: int = 0
    last_used: datetime | None = None
    first_used: datetime | None = None
