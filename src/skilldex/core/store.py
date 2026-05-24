"""Persist discovery + usage results into the sqlite db, and load them back."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from skilldex.core.db import session
from skilldex.core.models import Invocation, Skill, Source, UsageStats


def save_skills(db_path: Path, skills: list[Skill], sources: list[Source]) -> None:
    with session(db_path) as conn:
        conn.execute("DELETE FROM skills")
        conn.execute("DELETE FROM sources")
        for src in sources:
            conn.execute(
                "INSERT OR REPLACE INTO sources(label, kind, root) VALUES (?, ?, ?)",
                (src.label, src.kind, str(src.root)),
            )
        for s in skills:
            conn.execute(
                "INSERT OR REPLACE INTO skills"
                "(id, name, description, source_label, path, allowed_tools,"
                " trigger_text, body_preview, content_hash) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    s.id,
                    s.name,
                    s.description,
                    s.source.label,
                    str(s.path),
                    json.dumps(s.allowed_tools),
                    s.trigger_text,
                    s.body_preview,
                    s.content_hash,
                ),
            )


def load_skills(db_path: Path) -> list[Skill]:
    with session(db_path) as conn:
        src_rows = conn.execute("SELECT label, kind, root FROM sources").fetchall()
        sources = {
            r["label"]: Source(kind=r["kind"], label=r["label"], root=Path(r["root"]))
            for r in src_rows
        }
        rows = conn.execute(
            "SELECT id, name, description, source_label, path, allowed_tools,"
            " trigger_text, body_preview, content_hash FROM skills"
        ).fetchall()
    out: list[Skill] = []
    for r in rows:
        src = sources.get(r["source_label"])
        if src is None:
            continue
        out.append(
            Skill(
                id=r["id"],
                name=r["name"],
                description=r["description"],
                source=src,
                path=Path(r["path"]),
                allowed_tools=json.loads(r["allowed_tools"]),
                trigger_text=r["trigger_text"],
                body_preview=r["body_preview"],
                content_hash=r["content_hash"],
            )
        )
    return out


def save_invocations(db_path: Path, invocations: list[Invocation]) -> None:
    with session(db_path) as conn:
        conn.execute("DELETE FROM invocations")
        for inv in invocations:
            conn.execute(
                "INSERT INTO invocations"
                "(skill_name, skill_id, session_id, project, ts, args_preview)"
                " VALUES (?,?,?,?,?,?)",
                (
                    inv.skill_name,
                    inv.skill_id,
                    inv.session_id,
                    inv.project,
                    inv.ts.isoformat(),
                    inv.args_preview,
                ),
            )


def load_invocations(db_path: Path) -> list[Invocation]:
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT skill_name, skill_id, session_id, project, ts, args_preview"
            " FROM invocations ORDER BY ts"
        ).fetchall()
    out: list[Invocation] = []
    for r in rows:
        try:
            ts = datetime.fromisoformat(r["ts"])
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        out.append(
            Invocation(
                skill_name=r["skill_name"],
                skill_id=r["skill_id"],
                session_id=r["session_id"],
                project=r["project"],
                ts=ts,
                args_preview=r["args_preview"],
            )
        )
    return out


def stats_by_id(
    invocations: list[Invocation], skills: list[Skill]
) -> dict[str, UsageStats]:
    # thin re-export so callers don't need to import core.usage when they have the raw data
    from skilldex.core.usage import compute_stats

    return compute_stats(invocations, skills)
