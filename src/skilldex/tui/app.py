"""Textual TUI for skilldex.

Single-app design with a reactive left list + right detail pane. Bindings:

    /     focus the filter/search input
    s     switch the filter to semantic-search mode
    f     switch the filter to fuzzy name/description mode (default)
    a     open the analytics modal
    e     open the selected skill's SKILL.md in $EDITOR
    c     copy the invocation snippet for the selected skill to clipboard
    q     quit
"""
from __future__ import annotations

import os
import subprocess
from typing import ClassVar

try:
    import pyperclip  # type: ignore
except Exception:  # pragma: no cover - optional
    pyperclip = None  # type: ignore

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Input,
    Static,
)

from skilldex.core import search as search_mod
from skilldex.core import store as store_mod
from skilldex.core import usage as usage_mod
from skilldex.core.config import Config
from skilldex.core.models import Skill


class AnalyticsModal(ModalScreen):
    BINDINGS: ClassVar = [Binding("escape,q", "app.pop_screen", "close")]

    def __init__(self, summary: str) -> None:
        super().__init__()
        self._summary = summary

    def compose(self) -> ComposeResult:
        yield Vertical(Static(self._summary, id="analytics"), id="modal-body")


class SkilldexApp(App):
    CSS = """
    Screen { layout: vertical; }
    #main { height: 1fr; }
    #list-pane { width: 40%; border: solid gray; }
    #detail-pane { width: 1fr; border: solid gray; padding: 1 2; }
    #filter { dock: top; height: 3; border: tall $accent; }
    .mode-fuzzy { color: $accent; }
    .mode-semantic { color: $warning; }
    #analytics { padding: 1 2; }
    """

    BINDINGS: ClassVar = [
        Binding("/", "focus_filter", "filter"),
        Binding("s", "mode_semantic", "semantic"),
        Binding("f", "mode_fuzzy", "fuzzy"),
        Binding("a", "analytics", "analytics"),
        Binding("e", "edit", "edit"),
        Binding("c", "copy_invocation", "copy"),
        Binding("q,ctrl+c", "quit", "quit"),
    ]

    mode: reactive[str] = reactive("fuzzy")

    def __init__(self, cfg: Config) -> None:
        super().__init__()
        self.cfg = cfg
        self._skills: list[Skill] = []
        self._filtered: list[Skill] = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Input(placeholder="filter… (press / to focus, s for semantic)", id="filter")
        yield Horizontal(
            Vertical(
                DataTable(id="skill-table", zebra_stripes=True, cursor_type="row"),
                id="list-pane",
            ),
            Vertical(Static("", id="skill-detail"), id="detail-pane"),
            id="main",
        )
        yield Footer()

    def on_mount(self) -> None:
        self._skills = store_mod.load_skills(self.cfg.db_path)
        self._filtered = list(self._skills)
        table: DataTable = self.query_one("#skill-table", DataTable)
        table.add_columns("name", "source")
        self._refresh_table()
        self.title = f"skilldex — {len(self._skills)} skills"
        self.sub_title = "mode: fuzzy"

    def _refresh_table(self) -> None:
        table: DataTable = self.query_one("#skill-table", DataTable)
        table.clear()
        for s in self._filtered:
            table.add_row(s.name, s.source.label, key=s.id)
        if self._filtered:
            self._show_detail(self._filtered[0])
        else:
            self.query_one("#skill-detail", Static).update("(no matches)")

    def _show_detail(self, skill: Skill) -> None:
        lines = [
            f"[b]{skill.name}[/b]   [dim]{skill.source.label}[/dim]",
            "",
            skill.description or "[dim](no description)[/dim]",
            "",
            f"[b]Path:[/b] {skill.path}",
        ]
        if skill.allowed_tools:
            lines.append(f"[b]Allowed tools:[/b] {', '.join(skill.allowed_tools)}")
        if skill.trigger_text and skill.trigger_text != skill.description:
            lines.append("")
            lines.append("[b]Triggers:[/b]")
            lines.append(skill.trigger_text[:800])
        lines.append("")
        lines.append("[dim]e: edit   c: copy invocation   a: analytics[/dim]")
        self.query_one("#skill-detail", Static).update("\n".join(lines))

    # Filtering ---------------------------------------------------------------
    def _apply_fuzzy(self, query: str) -> list[Skill]:
        q = query.lower().strip()
        if not q:
            return list(self._skills)
        return [
            s
            for s in self._skills
            if q in s.name.lower()
            or q in s.description.lower()
            or q in s.source.label.lower()
        ]

    def _apply_semantic(self, query: str) -> list[Skill]:
        if not query.strip():
            return list(self._skills)
        hits = search_mod.search(self.cfg.db_path, query, k=25)
        by_id = {s.id: s for s in self._skills}
        return [by_id[h.skill_id] for h in hits if h.skill_id in by_id]

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "filter":
            return
        if self.mode == "semantic":
            self._filtered = self._apply_semantic(event.value)
        else:
            self._filtered = self._apply_fuzzy(event.value)
        self._refresh_table()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        key = event.row_key.value if event.row_key else None
        if key is None:
            return
        for s in self._filtered:
            if s.id == key:
                self._show_detail(s)
                break

    # Actions -----------------------------------------------------------------
    def _current_skill(self) -> Skill | None:
        table: DataTable = self.query_one("#skill-table", DataTable)
        row = table.cursor_row
        if row is None or row >= len(self._filtered):
            return None
        return self._filtered[row]

    def action_focus_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    def action_mode_semantic(self) -> None:
        self.mode = "semantic"
        self.sub_title = "mode: semantic"

    def action_mode_fuzzy(self) -> None:
        self.mode = "fuzzy"
        self.sub_title = "mode: fuzzy"

    def action_edit(self) -> None:
        skill = self._current_skill()
        if skill is None:
            return
        editor = os.environ.get("EDITOR", "vi")
        with self.suspend():
            subprocess.call([editor, str(skill.path)])

    def action_copy_invocation(self) -> None:
        skill = self._current_skill()
        if skill is None:
            return
        snippet = f"/{skill.name}"
        if pyperclip is not None:
            try:
                pyperclip.copy(snippet)
                self.notify(f"Copied: {snippet}")
                return
            except Exception:
                pass
        self.notify(f"Would copy (pyperclip unavailable): {snippet}")

    def action_analytics(self) -> None:
        invocations = store_mod.load_invocations(self.cfg.db_path)
        usage = usage_mod.compute_stats(invocations, self._skills)
        by_id = {s.id: s for s in self._skills}
        ranked = sorted(usage.values(), key=lambda u: u.total, reverse=True)
        used = [u for u in ranked if u.total > 0]
        dormant = [u for u in ranked if u.total == 0]

        lines = [
            f"[b]Total skills:[/b] {len(self._skills)}",
            f"[b]Used (ever):[/b] {len(used)}     "
            f"[b]Dormant:[/b] {len(dormant)}",
            "",
            "[b]Top 10[/b]",
        ]
        for u in used[:10]:
            s = by_id.get(u.skill_id)
            if not s:
                continue
            lines.append(f"  {u.total:>4} × {s.name}   [dim]{s.source.label}[/dim]")
        lines.append("")
        lines.append("[b]First 10 dormant[/b]")
        for u in dormant[:10]:
            s = by_id.get(u.skill_id)
            if not s:
                continue
            lines.append(f"       {s.name}   [dim]{s.source.label}[/dim]")
        lines.append("")
        lines.append("[dim]esc to close[/dim]")
        self.push_screen(AnalyticsModal("\n".join(lines)))
