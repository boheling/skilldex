"""Paths, env vars, and config resolution for skilldex."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def _xdg_cache_home() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def _home_claude() -> Path:
    return Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude")


@dataclass
class Config:
    claude_home: Path = field(default_factory=_home_claude)
    data_dir: Path = field(default_factory=lambda: _xdg_data_home() / "skilldex")
    cache_dir: Path = field(default_factory=lambda: _xdg_cache_home() / "skilldex")
    cwd: Path = field(default_factory=Path.cwd)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "skilldex.db"

    @property
    def embed_cache_dir(self) -> Path:
        return self.cache_dir / "embeddings"

    def skill_roots(self) -> list[tuple[str, Path]]:
        """Return (source_label, root_dir) pairs for every place skills can live.

        Handles four layouts:
        - ``~/.claude/skills`` — user-global.
        - ``~/.claude/plugins/<name>/skills`` — simple per-plugin layout (older style).
        - ``~/.claude/plugins/marketplaces/<marketplace>/plugins/<plugin>/skills`` —
          installed-plugin layout used by Claude Code today.
        - ``$PWD/.claude/skills`` — project-scoped.
        - ``$PWD/skill_packs/<pack>`` — vendored packs inside a repo.
        """
        roots: list[tuple[str, Path]] = []
        roots.append(("user", self.claude_home / "skills"))

        plugins_root = self.claude_home / "plugins"
        if plugins_root.exists():
            # Old-style: plugins/<name>/skills
            for plugin_dir in sorted(plugins_root.iterdir()):
                if not plugin_dir.is_dir() or plugin_dir.name in {"marketplaces", "cache"}:
                    continue
                if (plugin_dir / "skills").exists():
                    roots.append((f"plugin:{plugin_dir.name}", plugin_dir / "skills"))

            # Marketplace-style: plugins/marketplaces/<mkt>/plugins/<plugin>/skills
            markets = plugins_root / "marketplaces"
            if markets.exists():
                for market in sorted(markets.iterdir()):
                    market_plugins = market / "plugins"
                    if not market_plugins.exists():
                        continue
                    for plugin_dir in sorted(market_plugins.iterdir()):
                        skills_dir = plugin_dir / "skills"
                        if skills_dir.exists():
                            label = f"plugin:{plugin_dir.name}"
                            roots.append((label, skills_dir))

        project_local = self.cwd / ".claude" / "skills"
        if project_local.exists():
            roots.append(("project", project_local))

        packs_root = self.cwd / "skill_packs"
        if packs_root.exists():
            for pack in sorted(packs_root.iterdir()):
                if pack.is_dir():
                    roots.append((f"pack:{pack.name}", pack))

        return roots

    def projects_root(self) -> Path:
        """~/.claude/projects — contains per-project session JSONL files."""
        return self.claude_home / "projects"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.embed_cache_dir.mkdir(parents=True, exist_ok=True)


def load() -> Config:
    cfg = Config()
    cfg.ensure_dirs()
    return cfg
