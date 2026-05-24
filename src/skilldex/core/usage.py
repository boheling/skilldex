"""Parse Claude Code transcript JSONL files to find skill invocations.

Two signals are treated as invocations:

- ``tool_use`` blocks with ``name == "Skill"`` — programmatic calls by Claude.
- ``<command-name>/foo</command-name>`` tags in user-turn content — slash-command
  invocations typed by the user. These are by far the more common trigger.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from skilldex.core.config import Config
from skilldex.core.models import Invocation, Skill, UsageStats

_COMMAND_NAME_RE = re.compile(r"<command-name>/?([a-zA-Z0-9_:-]+)</command-name>")


def _decode_project_name(dir_name: str) -> str:
    """`~/.claude/projects/-Users-jingliu-foo` → `/Users/jingliu/foo`."""
    if dir_name.startswith("-"):
        return "/" + dir_name[1:].replace("-", "/")
    return dir_name


def _iter_content_blocks(entry: dict) -> Iterable[dict]:
    """Yield dict content blocks from an entry. Strings are handled elsewhere."""
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return
    content = msg.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                yield block


def _message_text(entry: dict) -> str:
    """Return any user-visible text from ``message.content``.

    Claude Code transcripts use two shapes for the ``content`` field:

    - A list of blocks (assistant turns + multi-block user turns).
    - A plain string (single-block user turns, including slash-command entries
      like ``<command-message>foo</command-message>\\n<command-name>/foo</command-name>``).
    """
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(parts)
    return ""


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _parse_session_file(path: Path, project: str) -> list[Invocation]:
    out: list[Invocation] = []
    session_id = path.stem
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = _parse_ts(entry.get("timestamp"))
                if ts is None:
                    continue

                # 1. Programmatic Skill tool_use blocks
                for block in _iter_content_blocks(entry):
                    if block.get("type") != "tool_use" or block.get("name") != "Skill":
                        continue
                    inp = block.get("input") or {}
                    skill_name = str(inp.get("skill") or "").strip()
                    if not skill_name:
                        continue
                    args = inp.get("args")
                    out.append(
                        Invocation(
                            skill_name=skill_name,
                            session_id=session_id,
                            project=project,
                            ts=ts,
                            args_preview=str(args)[:200] if args else None,
                        )
                    )

                # 2. <command-name> slash-command markers in user turn text.
                # Content is usually a string for these entries, not a block list.
                text = _message_text(entry)
                if text and "<command-name>" in text:
                    for m in _COMMAND_NAME_RE.finditer(text):
                        name = m.group(1)
                        if not name:
                            continue
                        out.append(
                            Invocation(
                                skill_name=name,
                                session_id=session_id,
                                project=project,
                                ts=ts,
                                args_preview=None,
                            )
                        )
    except OSError:
        pass
    return out


def scan_sessions(config: Config | None = None) -> list[Invocation]:
    """Scan every JSONL session across every project."""
    config = config or Config()
    root = config.projects_root()
    out: list[Invocation] = []
    if not root.exists():
        return out
    for project_dir in sorted(root.iterdir()):
        if not project_dir.is_dir():
            continue
        project = _decode_project_name(project_dir.name)
        for session_file in sorted(project_dir.rglob("*.jsonl")):
            out.extend(_parse_session_file(session_file, project))
    return out


_SOURCE_PRIORITY = {"user": 0, "project": 1, "pack": 2, "plugin": 3, "unknown": 4}


def match_invocations(invocations: list[Invocation], skills: list[Skill]) -> list[Invocation]:
    """Attach ``skill_id`` to invocations by matching the skill name.

    Resolution order:

    1. Namespaced match ``<ns>:<name>`` → find a skill whose source label
       matches (``plugin:<ns>`` or ``pack:<ns>``) and whose name matches.
    2. Exact single-name match → use that id.
    3. Multiple same-name matches → pick by source priority:
       ``user > project > pack > plugin``. This matches how Claude Code resolves
       ``/foo`` against a user library that may shadow packs/plugins.
    """
    by_name: dict[str, list[Skill]] = defaultdict(list)
    for s in skills:
        by_name[s.name].append(s)

    resolved: list[Invocation] = []
    for inv in invocations:
        name = inv.skill_name
        skill_id: str | None = None

        if ":" in name:
            ns, _, raw = name.partition(":")
            candidates = [
                s
                for s in by_name.get(raw, [])
                if s.source.label in (f"plugin:{ns}", f"pack:{ns}")
            ]
            if candidates:
                candidates.sort(key=lambda s: _SOURCE_PRIORITY.get(s.source.kind, 9))
                skill_id = candidates[0].id

        if skill_id is None:
            candidates = by_name.get(name, [])
            if len(candidates) == 1:
                skill_id = candidates[0].id
            elif len(candidates) > 1:
                candidates_sorted = sorted(
                    candidates, key=lambda s: _SOURCE_PRIORITY.get(s.source.kind, 9)
                )
                skill_id = candidates_sorted[0].id

        resolved.append(inv.model_copy(update={"skill_id": skill_id}))
    return resolved


def compute_stats(invocations: list[Invocation], skills: list[Skill]) -> dict[str, UsageStats]:
    """Aggregate invocations into per-skill UsageStats. Returns every skill_id keyed in."""
    now = datetime.now(timezone.utc)
    cutoff_7 = now - timedelta(days=7)
    cutoff_30 = now - timedelta(days=30)

    stats: dict[str, UsageStats] = {s.id: UsageStats(skill_id=s.id) for s in skills}
    for inv in invocations:
        if inv.skill_id is None or inv.skill_id not in stats:
            continue
        st = stats[inv.skill_id]
        ts = inv.ts if inv.ts.tzinfo else inv.ts.replace(tzinfo=timezone.utc)
        new_total = st.total + 1
        new_first = st.first_used if st.first_used and st.first_used < ts else ts
        new_last = st.last_used if st.last_used and st.last_used > ts else ts
        new_7 = st.last_7d + (1 if ts >= cutoff_7 else 0)
        new_30 = st.last_30d + (1 if ts >= cutoff_30 else 0)
        stats[inv.skill_id] = st.model_copy(
            update={
                "total": new_total,
                "first_used": new_first,
                "last_used": new_last,
                "last_7d": new_7,
                "last_30d": new_30,
            }
        )
    return stats
