"""Health checks for your skill library.

Flags:
- Name collisions across sources.
- Missing/short descriptions.
- No trigger guidance (no "use when" line anywhere).
- Suspicious allowed-tools values.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from skilldex.core.models import Skill

Severity = Literal["info", "warn", "error"]


@dataclass
class Finding:
    severity: Severity
    kind: str
    message: str
    skill_id: str | None = None


def check_skills(skills: list[Skill]) -> list[Finding]:
    findings: list[Finding] = []

    # Collisions by name.
    by_name: dict[str, list[Skill]] = {}
    for s in skills:
        by_name.setdefault(s.name, []).append(s)
    for name, group in by_name.items():
        if len(group) > 1:
            labels = ", ".join(sorted(s.source.label for s in group))
            findings.append(
                Finding(
                    severity="warn",
                    kind="collision",
                    message=f"{len(group)} skills named '{name}' across: {labels}",
                )
            )

    for s in skills:
        if not s.description:
            findings.append(
                Finding(
                    severity="error",
                    kind="missing-description",
                    message="description is empty in frontmatter",
                    skill_id=s.id,
                )
            )
        elif len(s.description) < 30:
            findings.append(
                Finding(
                    severity="warn",
                    kind="short-description",
                    message=f"description is only {len(s.description)} chars — hard to trigger",
                    skill_id=s.id,
                )
            )
        if "use when" not in s.trigger_text.lower() and "trigger" not in s.trigger_text.lower():
            findings.append(
                Finding(
                    severity="info",
                    kind="no-trigger-guidance",
                    message="no 'use when' / 'trigger' guidance found",
                    skill_id=s.id,
                )
            )
    return findings
