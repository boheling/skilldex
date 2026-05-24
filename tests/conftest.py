"""Shared fixtures: a synthetic ~/.claude tree and sample transcripts."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from skilldex.core.config import Config


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _skill_md(name: str, description: str, body: str = "") -> str:
    return f"""---
name: {name}
description: {description}
---

{body}
"""


@pytest.fixture
def fake_home(tmp_path: Path) -> Path:
    """A fake ~/.claude tree with user + plugin + project skills and two transcripts."""
    claude = tmp_path / ".claude"
    skills = claude / "skills"
    plugin_skills = claude / "plugins" / "gstack" / "skills"
    project_skills = tmp_path / "proj" / ".claude" / "skills"

    _write(
        skills / "deploy-checker" / "SKILL.md",
        _skill_md(
            "deploy-checker",
            "Check whether the latest deploy succeeded and produce a readable summary.",
            "Use when: you want to verify a deploy after shipping.\n\n## Trigger on 'verify deploy'",
        ),
    )
    _write(
        skills / "write-tests" / "SKILL.md",
        _skill_md(
            "write-tests",
            "Generate pytest unit tests for a module and run them.",
            "Use when a user asks for tests.",
        ),
    )
    _write(
        skills / "short-desc" / "SKILL.md",
        _skill_md("short-desc", "short"),
    )
    _write(
        plugin_skills / "review" / "SKILL.md",
        _skill_md(
            "review",
            "Review a diff for safety and regressions before merging it.",
            "Use when landing a PR.",
        ),
    )
    # collision with user's `deploy-checker` under the plugin namespace
    _write(
        plugin_skills / "deploy-checker" / "SKILL.md",
        _skill_md(
            "deploy-checker",
            "Plugin's own deploy checker flavor.",
            "Use when verifying a deploy on the gstack stack.",
        ),
    )
    _write(
        project_skills / "runbook" / "SKILL.md",
        _skill_md(
            "runbook",
            "Write an incident runbook with rollback and escalation steps.",
            "Use when drafting a runbook.",
        ),
    )

    # Pack-installed-in-user-dir: ~/.claude/skills/<pack>/<skill>/SKILL.md — e.g. gstack.
    _write(
        skills / "gstack" / "health" / "SKILL.md",
        _skill_md(
            "health",
            "gstack's code health dashboard — lint, types, tests, dead code.",
            "Use when the user asks 'is the codebase healthy?'.",
        ),
    )
    _write(
        skills / "gstack" / ".agents" / "skills" / "gstack-ship" / "SKILL.md",
        _skill_md(
            "gstack-ship",
            "Pack-style layout inside .agents/skills/.",
            "Use when landing code.",
        ),
    )

    # Symlinked skill — simulates ~/.claude/skills/foo -> /other/skills/foo,
    # which is how users typically share project-local skills with their user dir.
    real_skill = tmp_path / "external" / "linked-skill"
    _write(
        real_skill / "SKILL.md",
        _skill_md(
            "linked-skill",
            "A skill that lives outside ~/.claude/skills but is symlinked in.",
            "Use when testing symlink discovery.",
        ),
    )
    link = skills / "linked-skill"
    try:
        link.symlink_to(real_skill, target_is_directory=True)
    except OSError:
        # On platforms that forbid symlinks without privilege, skip gracefully.
        pass
    return claude


@pytest.fixture
def fake_transcripts(fake_home: Path) -> Path:
    """Three session files with Skill tool uses — covers recent, older, and unmatched."""
    proj_dir = fake_home / "projects" / "-Users-x-demo"
    proj_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    sessions = [
        (
            "sess-a",
            now - timedelta(days=1),
            [
                {"name": "Skill", "input": {"skill": "deploy-checker", "args": "prod"}},
                {"name": "Skill", "input": {"skill": "write-tests"}},
                {"name": "NotASkill", "input": {}},
            ],
        ),
        (
            "sess-b",
            now - timedelta(days=20),
            [
                {"name": "Skill", "input": {"skill": "write-tests"}},
                {"name": "Skill", "input": {"skill": "nonexistent-skill"}},
            ],
        ),
        (
            "sess-c",
            now - timedelta(days=200),
            [{"name": "Skill", "input": {"skill": "runbook"}}],
        ),
    ]

    for session_id, ts, tool_uses in sessions:
        path = proj_dir / f"{session_id}.jsonl"
        lines = []
        for i, tu in enumerate(tool_uses):
            entry = {
                "timestamp": (ts + timedelta(seconds=i)).isoformat(),
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": f"tool-{i}",
                            "name": tu["name"],
                            "input": tu["input"],
                        }
                    ]
                },
            }
            lines.append(json.dumps(entry))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Extra session: slash-command invocation — content is a string, not a block list.
    # This is how Claude Code records `/foo` typed by the user.
    slash = proj_dir / "sess-slash.jsonl"
    entry = {
        "timestamp": (now - timedelta(hours=2)).isoformat(),
        "type": "user",
        "message": {
            "role": "user",
            "content": (
                "<command-message>runbook</command-message>\n"
                "<command-name>/runbook</command-name>\n"
                "<command-args></command-args>"
            ),
        },
    }
    slash.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    return proj_dir


@pytest.fixture
def fake_config(
    fake_home: Path, fake_transcripts: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Config:
    """A Config pointed at our fake tree, with writable data/cache dirs."""
    monkeypatch.setenv("SKILLDEX_EMBED", "hash")  # deterministic + offline
    cfg = Config(
        claude_home=fake_home,
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        cwd=tmp_path / "proj",
    )
    cfg.ensure_dirs()
    return cfg
