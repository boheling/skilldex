"""Walk skill roots and produce Skill objects, plus a collision report."""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from skilldex.core.config import Config
from skilldex.core.models import Skill, Source, SourceKind
from skilldex.core.parser import parse_skill_md


@dataclass
class DiscoveryResult:
    skills: list[Skill] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    # name -> list of skills using that name (len>1 means collision)
    collisions: dict[str, list[Skill]] = field(default_factory=dict)
    unreadable: list[Path] = field(default_factory=list)


def _source_kind(label: str) -> SourceKind:
    if label == "user":
        return "user"
    if label.startswith("plugin:"):
        return "plugin"
    if label == "project":
        return "project"
    if label.startswith("pack:"):
        return "pack"
    return "unknown"


def _reclassify_user(md_path: Path, user_root: Path) -> tuple[SourceKind, str]:
    """Detect whether a SKILL.md under ``~/.claude/skills`` is really a pack skill.

    Two patterns are recognized as packs:

    1. **Nested layout** — depth > 2 under the user root. Skill packs like gstack
       install their skills as ``<pack>/<skill>/SKILL.md`` or
       ``<pack>/.agents/skills/<skill>/SKILL.md``. A plain user skill is always
       exactly ``<name>/SKILL.md``. Any deeper skill is treated as belonging to
       a pack whose name is the first directory segment.

    2. **Symlink pointing into skill_packs/** — realpath contains
       ``skill_packs/<pack>/``. This covers linked repos like innoforge.

    Returns ``(kind, label)``. Defaults to ``("user", "user")``.
    """
    try:
        rel_parts = md_path.relative_to(user_root).parts
    except ValueError:
        return "user", "user"

    if len(rel_parts) > 2:
        pack = rel_parts[0]
        return "pack", f"pack:{pack}"

    real_parts = Path(os.path.realpath(md_path)).parts
    try:
        idx = real_parts.index("skill_packs")
        if idx + 1 < len(real_parts):
            pack = real_parts[idx + 1]
            return "pack", f"pack:{pack}"
    except ValueError:
        pass

    return "user", "user"


def _iter_skill_mds(root: Path) -> list[Path]:
    """Walk ``root`` for SKILL.md files, following symlinked directories.

    ``Path.rglob`` does not follow symlinks, which hides skills that a user has
    linked into ``~/.claude/skills``. We use ``os.walk(followlinks=True)`` with a
    realpath-visited guard to stay symlink-loop-safe.
    """
    if not root.exists():
        return []
    visited: set[str] = set()
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        real = os.path.realpath(dirpath)
        if real in visited:
            dirnames[:] = []
            continue
        visited.add(real)
        if "SKILL.md" in filenames:
            found.append(Path(dirpath) / "SKILL.md")
    return sorted(found)


def discover(config: Config | None = None) -> DiscoveryResult:
    config = config or Config()
    result = DiscoveryResult()
    seen_ids: set[str] = set()
    by_name: dict[str, list[Skill]] = defaultdict(list)
    sources_by_label: dict[str, Source] = {}

    def _get_source(kind: SourceKind, label: str, root: Path) -> Source:
        s = sources_by_label.get(label)
        if s is None:
            s = Source(kind=kind, label=label, root=root)
            sources_by_label[label] = s
        return s

    for label, root in config.skill_roots():
        default_kind = _source_kind(label)
        _get_source(default_kind, label, root)  # register even if empty

        for skill_md in _iter_skill_mds(root):
            if label == "user":
                eff_kind, eff_label = _reclassify_user(skill_md, root)
            else:
                eff_kind, eff_label = default_kind, label
            source = _get_source(eff_kind, eff_label, root)

            skill = parse_skill_md(skill_md, source)
            if skill is None:
                result.unreadable.append(skill_md)
                continue
            if skill.id in seen_ids:
                continue
            seen_ids.add(skill.id)
            result.skills.append(skill)
            by_name[skill.name].append(skill)

    result.sources = list(sources_by_label.values())
    result.collisions = {name: lst for name, lst in by_name.items() if len(lst) > 1}
    return result
