"""Parse a SKILL.md file into a Skill model."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import frontmatter

from skilldex.core.models import Skill, Source

_TRIGGER_PATTERNS = [
    re.compile(r"(?:use when|trigger on|triggers?:?|invoke when)\s*[:\-]?\s*(.+)", re.IGNORECASE),
]


def _extract_trigger_text(description: str, body: str) -> str:
    """Combine description with any 'use when' / 'trigger on' lines from the body."""
    lines: list[str] = [description.strip()] if description else []
    for line in body.splitlines():
        stripped = line.strip("-*•  \t")
        for pat in _TRIGGER_PATTERNS:
            m = pat.search(stripped)
            if m:
                lines.append(m.group(0).strip())
                break
    return "\n".join(lines)


def _as_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value]
    if isinstance(value, str):
        return [s.strip() for s in re.split(r"[,\n]", value) if s.strip()]
    return [str(value)]


def _content_hash(name: str, description: str, body: str) -> str:
    h = hashlib.sha256()
    h.update(name.encode())
    h.update(b"\0")
    h.update(description.encode())
    h.update(b"\0")
    h.update(body.encode())
    return h.hexdigest()[:16]


def parse_skill_md(path: Path, source: Source) -> Skill | None:
    """Parse one SKILL.md. Returns None if frontmatter is unreadable or name is missing."""
    try:
        post = frontmatter.load(path)
    except Exception:
        return None

    meta = post.metadata or {}
    name = str(meta.get("name") or path.parent.name).strip()
    if not name:
        return None

    description = str(meta.get("description") or "").strip()
    allowed_tools = _as_list(meta.get("allowed-tools") or meta.get("allowed_tools"))
    body = post.content or ""
    trigger = _extract_trigger_text(description, body)
    preview = body.strip()[:500]

    skill_id = f"{source.label}:{name}"

    return Skill(
        id=skill_id,
        name=name,
        description=description,
        source=source,
        path=path,
        allowed_tools=allowed_tools,
        trigger_text=trigger,
        body_preview=preview,
        content_hash=_content_hash(name, description, body),
    )
