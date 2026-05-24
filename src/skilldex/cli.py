"""skilldex — top-level CLI."""
from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from skilldex.core import config as config_mod
from skilldex.core import discovery as discovery_mod
from skilldex.core import doctor as doctor_mod
from skilldex.core import search as search_mod
from skilldex.core import store as store_mod
from skilldex.core import usage as usage_mod

app = typer.Typer(help="A dashboard for your agentic skills.", no_args_is_help=True)
console = Console()


def _load_config() -> config_mod.Config:
    return config_mod.load()


@app.command()
def index(
    sources: str = typer.Option(
        "",
        "--sources",
        help="Comma-separated filter: user,plugins,project,pack (default: all).",
    ),
    skip_usage: bool = typer.Option(False, help="Skip transcript scan (skills only)."),
    skip_embed: bool = typer.Option(
        False, help="Skip embedding build (useful for the first offline run)."
    ),
) -> None:
    """Scan skill sources + transcripts and rebuild the local index."""
    cfg = _load_config()
    want = {s.strip() for s in sources.split(",") if s.strip()}

    console.print("[bold]Discovering skills…[/bold]")
    result = discovery_mod.discover(cfg)
    skills = result.skills
    if want:
        def keep(label: str) -> bool:
            if "user" in want and label == "user":
                return True
            if "plugins" in want and label.startswith("plugin:"):
                return True
            if "project" in want and label == "project":
                return True
            if "pack" in want and label.startswith("pack:"):
                return True
            return False

        skills = [s for s in skills if keep(s.source.label)]
    store_mod.save_skills(cfg.db_path, skills, result.sources)
    console.print(
        f"  [green]{len(skills)}[/green] skills across "
        f"[green]{len(result.sources)}[/green] sources"
    )
    if result.collisions:
        console.print(f"  [yellow]{len(result.collisions)}[/yellow] name collisions")
    if result.unreadable:
        console.print(f"  [red]{len(result.unreadable)}[/red] unreadable SKILL.md files")

    if not skip_usage:
        console.print("[bold]Scanning transcripts…[/bold]")
        raw = usage_mod.scan_sessions(cfg)
        resolved = usage_mod.match_invocations(raw, skills)
        store_mod.save_invocations(cfg.db_path, resolved)
        matched = sum(1 for i in resolved if i.skill_id)
        console.print(
            f"  [green]{len(resolved)}[/green] invocations ({matched} matched to skills)"
        )

    if not skip_embed:
        console.print("[bold]Building embedding index…[/bold]")
        n = search_mod.build_index(cfg.db_path, skills)
        console.print(f"  [green]{n}[/green] new embeddings")

    console.print(f"\n[dim]DB: {cfg.db_path}[/dim]")


@app.command("list")
def list_cmd(
    source: str = typer.Option("", help="Filter by source label (user, plugin:gstack, …)."),
    limit: int = typer.Option(50, help="Max rows."),
) -> None:
    """List skills from the local index."""
    cfg = _load_config()
    skills = store_mod.load_skills(cfg.db_path)
    if source:
        skills = [s for s in skills if s.source.label == source]
    skills = sorted(skills, key=lambda s: (s.source.label, s.name))[:limit]
    table = Table(title=f"{len(skills)} skills")
    table.add_column("name", style="bold")
    table.add_column("source", style="cyan")
    table.add_column("description")
    for s in skills:
        desc = s.description[:80] + ("…" if len(s.description) > 80 else "")
        table.add_row(s.name, s.source.label, desc)
    console.print(table)


@app.command()
def search(query: str, k: int = typer.Option(5, help="How many hits.")) -> None:
    """Semantic search over your indexed skills."""
    cfg = _load_config()
    skills = store_mod.load_skills(cfg.db_path)
    by_id = {s.id: s for s in skills}
    hits = search_mod.search(cfg.db_path, query, k=k)
    if not hits:
        console.print("[yellow]No hits. Have you run `skilldex index`?[/yellow]")
        raise typer.Exit(1)
    table = Table(title=f"top {len(hits)} for: {query!r}")
    table.add_column("score", justify="right")
    table.add_column("name", style="bold")
    table.add_column("source", style="cyan")
    table.add_column("description")
    for hit in hits:
        s = by_id.get(hit.skill_id)
        if s is None:
            continue
        desc = s.description[:70] + ("…" if len(s.description) > 70 else "")
        table.add_row(f"{hit.score:.3f}", s.name, s.source.label, desc)
    console.print(table)


@app.command()
def stats(top: int = typer.Option(10, help="How many rows per section.")) -> None:
    """Show top-used and dormant skills."""
    cfg = _load_config()
    skills = store_mod.load_skills(cfg.db_path)
    invocations = store_mod.load_invocations(cfg.db_path)
    by_id = {s.id: s for s in skills}
    usage = usage_mod.compute_stats(invocations, skills)

    ranked = sorted(usage.values(), key=lambda u: u.total, reverse=True)
    top_rows = [u for u in ranked if u.total > 0][:top]
    dormant = [u for u in ranked if u.total == 0][:top]

    t1 = Table(title="Top skills")
    t1.add_column("name", style="bold")
    t1.add_column("total", justify="right")
    t1.add_column("7d", justify="right")
    t1.add_column("30d", justify="right")
    t1.add_column("last used", style="dim")
    for u in top_rows:
        s = by_id.get(u.skill_id)
        if not s:
            continue
        last = u.last_used.strftime("%Y-%m-%d") if u.last_used else ""
        t1.add_row(s.name, str(u.total), str(u.last_7d), str(u.last_30d), last)
    console.print(t1)

    t2 = Table(title="Dormant (never used)")
    t2.add_column("name", style="bold")
    t2.add_column("source", style="cyan")
    for u in dormant:
        s = by_id.get(u.skill_id)
        if not s:
            continue
        t2.add_row(s.name, s.source.label)
    console.print(t2)


@app.command()
def doctor() -> None:
    """Health check: collisions, missing descriptions, weak triggers."""
    cfg = _load_config()
    skills = store_mod.load_skills(cfg.db_path)
    findings = doctor_mod.check_skills(skills)
    if not findings:
        console.print("[green]All clear.[/green]")
        return
    by_sev: dict[str, list[doctor_mod.Finding]] = {}
    for f in findings:
        by_sev.setdefault(f.severity, []).append(f)
    for sev in ("error", "warn", "info"):
        bucket = by_sev.get(sev, [])
        if not bucket:
            continue
        color = {"error": "red", "warn": "yellow", "info": "cyan"}[sev]
        console.print(f"[{color}]{sev.upper()}[/] — {len(bucket)}")
        for f in bucket[:50]:
            target = f.skill_id or "(global)"
            console.print(f"  [{color}]•[/] {f.kind}: {target} — {f.message}")


@app.command()
def tui() -> None:
    """Launch the Textual TUI."""
    from skilldex.tui.app import SkilldexApp

    cfg = _load_config()
    SkilldexApp(cfg).run()


@app.command()
def web(
    host: str = typer.Option("127.0.0.1"),
    port: int = typer.Option(8765),
) -> None:
    """Launch the FastAPI web dashboard."""
    import uvicorn

    from skilldex.web.app import create_app

    cfg = _load_config()
    uvicorn.run(create_app(cfg), host=host, port=port, log_level="info")


@app.command()
def info() -> None:
    """Print resolved paths, for debugging."""
    cfg = _load_config()
    roots = cfg.skill_roots()
    console.print(f"[bold]claude_home[/bold]: {cfg.claude_home}")
    console.print(f"[bold]db_path[/bold]: {cfg.db_path}")
    console.print(f"[bold]projects_root[/bold]: {cfg.projects_root()}")
    console.print(f"[bold]skill roots[/bold] ({len(roots)}):")
    for label, root in roots:
        exists = "ok" if root.exists() else "missing"
        console.print(f"  {label}: {root} [{exists}]")


if __name__ == "__main__":
    app()
