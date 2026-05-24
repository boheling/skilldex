"""FastAPI + Jinja2 + HTMX dashboard."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from skilldex.core import external as external_mod
from skilldex.core import search as search_mod
from skilldex.core import store as store_mod
from skilldex.core import usage as usage_mod
from skilldex.core.config import Config
from skilldex.core.doctor import check_skills
from skilldex.core.models import Invocation, Skill, UsageStats

HERE = Path(__file__).parent
TEMPLATES_DIR = HERE / "templates"
STATIC_DIR = HERE / "static"


def _empty_stats(skill_id: str) -> UsageStats:
    return UsageStats(skill_id=skill_id)


# ---------- view helpers ----------------------------------------------------


def _collision_names(skills: list[Skill]) -> set[str]:
    by_name: dict[str, list[Skill]] = defaultdict(list)
    for s in skills:
        by_name[s.name].append(s)
    return {n for n, g in by_name.items() if len(g) > 1}


def _buckets(
    invocations: list[Invocation],
    skill_id: str | None = None,
    days: int = 30,
) -> list[int]:
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days - 1)).date()
    out = [0] * days
    for inv in invocations:
        if skill_id is not None and inv.skill_id != skill_id:
            continue
        d = (inv.ts.astimezone(timezone.utc).date() - start).days
        if 0 <= d < days:
            out[d] += 1
    return out


def _spark_svg(buckets: list[int], w: int = 140, h: int = 28) -> str:
    if not buckets or max(buckets) == 0:
        return (
            f'<svg class="spark dim" viewBox="0 0 {w} {h}">'
            f'<line x1="0" y1="{h-1}" x2="{w}" y2="{h-1}" stroke="currentColor" '
            f'stroke-opacity=".18"/></svg>'
        )
    peak = max(buckets)
    n = len(buckets)
    step = w / max(n - 1, 1)
    pts = []
    dots = []
    for i, v in enumerate(buckets):
        x = i * step
        y = h - 2 - (v / peak) * (h - 4)
        pts.append(f"{x:.1f},{y:.1f}")
        if v > 0:
            dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.6" fill="currentColor"/>')
    return (
        f'<svg class="spark" viewBox="0 0 {w} {h}">'
        f'<polyline points="{" ".join(pts)}" fill="none" stroke="currentColor" '
        f'stroke-width="1.6" stroke-linejoin="round"/>{"".join(dots)}</svg>'
    )


def _bar_svg(buckets: list[int], w: int = 420, h: int = 72) -> str:
    if not buckets:
        return ""
    peak = max(buckets) or 1
    n = len(buckets)
    gap = 2
    bar_w = max((w - gap * (n - 1)) / n, 1)
    bars = []
    for i, v in enumerate(buckets):
        bh = (v / peak) * (h - 4)
        x = i * (bar_w + gap)
        y = h - bh
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
            f'rx="1" fill="currentColor" fill-opacity="{0.4 + 0.6 * (v / peak):.2f}"/>'
        )
    return f'<svg class="bars" viewBox="0 0 {w} {h}">{"".join(bars)}</svg>'


def _trend(stats: UsageStats) -> tuple[str, str]:
    """Return (direction, label) — direction is 'up' / 'down' / 'flat' / 'new'."""
    if stats.total == 0:
        return "flat", "—"
    # Infer a "prior 7d" window: total in 30d window minus last 7d, divided by ~3 weeks.
    prev_3wk = max(stats.last_30d - stats.last_7d, 0)
    prev_avg = prev_3wk / 3 if prev_3wk else 0
    cur = stats.last_7d
    if prev_avg == 0 and cur > 0:
        return "up", "new"
    if prev_avg == 0 and cur == 0:
        return "flat", "idle"
    if cur > prev_avg * 1.2:
        return "up", f"+{cur - prev_avg:.0f}/wk"
    if cur < prev_avg * 0.8:
        return "down", f"−{prev_avg - cur:.0f}/wk"
    return "flat", "steady"


def _interest_texts(
    skills: list[Skill], stats_map: dict[str, UsageStats]
) -> tuple[list[str], list[str]]:
    """Return (texts, topic_labels) built from the user's top-used skills."""
    by_id = {s.id: s for s in skills}
    top_used = sorted(
        (u for u in stats_map.values() if u.total > 0),
        key=lambda u: u.total,
        reverse=True,
    )[:5]
    texts = [by_id[u.skill_id].search_text for u in top_used if u.skill_id in by_id]
    topics: list[str] = []
    for u in top_used[:2]:
        s = by_id.get(u.skill_id)
        if s and s.description:
            tok = s.description.strip().split(".")[0][:60]
            if tok:
                topics.append(tok)
    return texts, topics


def _marketplace_recommendations(
    cfg: Config,
    skills: list[Skill],
    stats_map: dict[str, UsageStats],
    k: int = 4,
) -> list[external_mod.DiscoverResult]:
    """Uninstalled plugins from the user's local marketplaces, semantically ranked."""
    texts, topics = _interest_texts(skills, stats_map)
    try:
        return external_mod.recommend(cfg, texts, k=k, user_topics=topics)
    except Exception:
        return []


def _clawhub_recommendations(
    skills: list[Skill],
    stats_map: dict[str, UsageStats],
    k: int = 6,
) -> list[external_mod.ClawhubHit]:
    """Community skills from clawhub.ai, searched against the user's interests.

    Returns [] if clawhub is unreachable — the UI degrades gracefully.
    """
    texts, _ = _interest_texts(skills, stats_map)
    try:
        return external_mod.clawhub_recommend(texts, k=k, enrich=True)
    except Exception:
        return []


def _build_grid_view(
    cfg: Config,
    source: str = "",
    filter_: str = "all",
    sort: str = "usage",
) -> dict[str, Any]:
    """Data for the /skills browsing page."""
    skills = store_mod.load_skills(cfg.db_path)
    invocations = store_mod.load_invocations(cfg.db_path)
    stats_map = usage_mod.compute_stats(invocations, skills)
    collisions = _collision_names(skills)

    view = list(skills)
    if source:
        view = [s for s in view if s.source.label == source]
    if filter_ == "used":
        view = [s for s in view if stats_map[s.id].total > 0]
    elif filter_ == "dormant":
        view = [s for s in view if stats_map[s.id].total == 0]
    elif filter_ == "collisions":
        view = [s for s in view if s.name in collisions]

    _epoch = datetime.min.replace(tzinfo=timezone.utc)
    sort_keys = {
        "name": lambda s: s.name.lower(),
        "usage": lambda s: (-stats_map[s.id].total, s.name.lower()),
        "recent": lambda s: (
            -(stats_map[s.id].last_used or _epoch).timestamp(),
            s.name.lower(),
        ),
        "source": lambda s: (s.source.label, s.name.lower()),
    }
    view.sort(key=sort_keys.get(sort, sort_keys["usage"]))

    cards = [
        {"skill": s, "stats": stats_map[s.id], "collision": s.name in collisions}
        for s in view
    ]

    source_counts = Counter(s.source.label for s in skills)
    summary = {
        "total": len(skills),
        "used": sum(1 for s in skills if stats_map[s.id].total > 0),
        "dormant": sum(1 for s in skills if stats_map[s.id].total == 0),
        "collisions": len({s.name for s in skills if s.name in collisions}),
    }

    return {
        "cards": cards,
        "summary": summary,
        "sources": source_counts.most_common(),
        "source": source,
        "filter": filter_,
        "sort": sort,
    }


# ---------- FastAPI ---------------------------------------------------------


def create_app(cfg: Config) -> FastAPI:
    app = FastAPI(title="skilldex")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["cfg"] = cfg
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ---- dashboard /--------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        skills = store_mod.load_skills(cfg.db_path)
        invocations = store_mod.load_invocations(cfg.db_path)
        stats_map = usage_mod.compute_stats(invocations, skills)
        by_id = {s.id: s for s in skills}
        collisions = _collision_names(skills)

        summary = {
            "total": len(skills),
            "used": sum(1 for s in skills if stats_map[s.id].total > 0),
            "dormant": sum(1 for s in skills if stats_map[s.id].total == 0),
            "collisions": len(collisions),
            "invocations": len(invocations),
            "invocations_30d": sum(
                1
                for inv in invocations
                if inv.ts
                >= datetime.now(timezone.utc) - timedelta(days=30)
            ),
            "invocations_7d": sum(
                1
                for inv in invocations
                if inv.ts
                >= datetime.now(timezone.utc) - timedelta(days=7)
            ),
        }

        # Top-5 with trend + sparkline
        ranked = sorted(
            (u for u in stats_map.values() if u.total > 0),
            key=lambda u: u.total,
            reverse=True,
        )[:5]
        top_rows = []
        for u in ranked:
            s = by_id.get(u.skill_id)
            if not s:
                continue
            trend_dir, trend_label = _trend(u)
            spark = _spark_svg(_buckets(invocations, u.skill_id, 30), w=120, h=24)
            top_rows.append(
                {
                    "skill": s,
                    "stats": u,
                    "trend_dir": trend_dir,
                    "trend_label": trend_label,
                    "spark": spark,
                    "collision": s.name in collisions,
                }
            )

        # 30-day activity bars
        global_buckets = _buckets(invocations, None, 30)
        activity_bars = _bar_svg(global_buckets, w=520, h=80)

        # Community recommendations. ClawHub is the primary "hot on the internet"
        # source. Local marketplaces surface uninstalled plugins from configs
        # the user already has.
        clawhub_recs = _clawhub_recommendations(skills, stats_map, k=6)
        market_recs = _marketplace_recommendations(cfg, skills, stats_map, k=4)

        # Doctor summary
        findings = check_skills(skills)
        doctor_counts = {"error": 0, "warn": 0, "info": 0}
        for f in findings:
            doctor_counts[f.severity] = doctor_counts.get(f.severity, 0) + 1

        # Source breakdown (bar strip)
        source_counts = Counter(s.source.label for s in skills)
        total_s = sum(source_counts.values()) or 1
        source_rows = [
            {"label": lbl, "count": c, "pct": round(100 * c / total_s)}
            for lbl, c in source_counts.most_common()
        ]

        # Recent activity (last 10 invocations)
        recent = sorted(
            (i for i in invocations if i.skill_id is not None),
            key=lambda i: i.ts,
            reverse=True,
        )[:10]
        recent_rows = []
        for inv in recent:
            s = by_id.get(inv.skill_id) if inv.skill_id else None
            recent_rows.append(
                {
                    "skill_id": inv.skill_id,
                    "skill_name": inv.skill_name,
                    "skill": s,
                    "ts": inv.ts,
                    "project": inv.project,
                }
            )

        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {
                "summary": summary,
                "top_rows": top_rows,
                "activity_bars": activity_bars,
                "activity_peak": max(global_buckets) if global_buckets else 0,
                "clawhub_recs": clawhub_recs,
                "market_recs": market_recs,
                "doctor_counts": doctor_counts,
                "doctor_total": len(findings),
                "source_rows": source_rows,
                "recent": recent_rows,
            },
        )

    # ---- /skills (grid browsing) -------------------------------------------

    @app.get("/skills", response_class=HTMLResponse)
    def skills_page(
        request: Request,
        source: str = "",
        filter: str = "all",
        sort: str = "usage",
    ):
        ctx = _build_grid_view(cfg, source=source, filter_=filter, sort=sort)
        template = (
            "_grid.html" if request.headers.get("HX-Request") else "skills.html"
        )
        return templates.TemplateResponse(request, template, ctx)

    # ---- search ------------------------------------------------------------

    @app.get("/search", response_class=HTMLResponse)
    def search_page(request: Request, q: str = Query(""), k: int = 10):
        skills = store_mod.load_skills(cfg.db_path)
        invocations = store_mod.load_invocations(cfg.db_path)
        stats_map = usage_mod.compute_stats(invocations, skills)
        by_id = {s.id: s for s in skills}
        collisions = _collision_names(skills)

        hits = search_mod.search(cfg.db_path, q, k=k) if q else []
        results = []
        for h in hits:
            s = by_id.get(h.skill_id)
            if not s:
                continue
            results.append(
                {
                    "score": h.score,
                    "skill": s,
                    "stats": stats_map[s.id],
                    "collision": s.name in collisions,
                }
            )

        template = (
            "_search_results.html"
            if request.headers.get("HX-Request")
            else "search.html"
        )
        return templates.TemplateResponse(
            request, template, {"q": q, "results": results, "total": len(skills)}
        )

    @app.get("/api/quick-search", response_class=HTMLResponse)
    def quick_search(request: Request, q: str = ""):
        if not q.strip():
            return HTMLResponse("")
        skills = store_mod.load_skills(cfg.db_path)
        by_id = {s.id: s for s in skills}
        hits = search_mod.search(cfg.db_path, q, k=6)
        results = [(h, by_id[h.skill_id]) for h in hits if h.skill_id in by_id]
        return templates.TemplateResponse(
            request, "_quick_search.html", {"q": q, "results": results}
        )

    # ---- detail ------------------------------------------------------------

    @app.get("/skill/{skill_id:path}", response_class=HTMLResponse)
    def skill_detail(request: Request, skill_id: str):
        skills = store_mod.load_skills(cfg.db_path)
        by_id = {s.id: s for s in skills}
        skill = by_id.get(skill_id)
        if skill is None:
            return HTMLResponse(f"unknown skill: {skill_id}", status_code=404)

        all_invocations = store_mod.load_invocations(cfg.db_path)
        invocations = sorted(
            (i for i in all_invocations if i.skill_id == skill.id),
            key=lambda i: i.ts,
            reverse=True,
        )
        stats = usage_mod.compute_stats(all_invocations, skills).get(
            skill.id, _empty_stats(skill.id)
        )

        buckets = _buckets(all_invocations, skill.id, 30)
        sparkline = _spark_svg(buckets, w=340, h=56)
        trend_dir, trend_label = _trend(stats)

        siblings = [
            s
            for s in skills
            if s.source.label == skill.source.label and s.id != skill.id
        ][:6]
        collisions = [s for s in skills if s.name == skill.name and s.id != skill.id]

        return templates.TemplateResponse(
            request,
            "skill.html",
            {
                "skill": skill,
                "stats": stats,
                "trend_dir": trend_dir,
                "trend_label": trend_label,
                "invocations": invocations[:25],
                "invocations_total": len(invocations),
                "sparkline": sparkline,
                "siblings": siblings,
                "collisions": collisions,
            },
        )

    # ---- analytics ---------------------------------------------------------

    @app.get("/analytics", response_class=HTMLResponse)
    def analytics(request: Request):
        skills = store_mod.load_skills(cfg.db_path)
        invocations = store_mod.load_invocations(cfg.db_path)
        by_id = {s.id: s for s in skills}
        stats_map = usage_mod.compute_stats(invocations, skills)
        ranked = sorted(stats_map.values(), key=lambda u: u.total, reverse=True)
        used = [u for u in ranked if u.total > 0]

        top = used[:15]
        peak = max((u.total for u in top), default=1)
        top_rows = []
        for u in top:
            s = by_id.get(u.skill_id)
            if not s:
                continue
            trend_dir, trend_label = _trend(u)
            spark = _spark_svg(_buckets(invocations, u.skill_id, 30), w=160, h=24)
            top_rows.append(
                {
                    "stats": u,
                    "skill": s,
                    "pct": round(100 * u.total / peak),
                    "spark": spark,
                    "trend_dir": trend_dir,
                    "trend_label": trend_label,
                }
            )

        dormant = [u for u in ranked if u.total == 0]
        dormant_rows = [
            {"stats": u, "skill": by_id[u.skill_id]}
            for u in dormant
            if u.skill_id in by_id
        ][:40]

        global_buckets = _buckets(invocations, None, 30)
        activity_bars = _bar_svg(global_buckets, w=600, h=80)

        source_counts = Counter(s.source.label for s in skills)
        total_s = sum(source_counts.values()) or 1
        source_rows = [
            {"label": l, "count": c, "pct": round(100 * c / total_s)}
            for l, c in source_counts.most_common()
        ]

        return templates.TemplateResponse(
            request,
            "analytics.html",
            {
                "summary": {
                    "total": len(skills),
                    "used": len(used),
                    "dormant": len(dormant),
                    "invocations": len(invocations),
                },
                "top_rows": top_rows,
                "dormant_rows": dormant_rows,
                "activity_bars": activity_bars,
                "activity_peak": max(global_buckets) if global_buckets else 0,
                "source_rows": source_rows,
            },
        )

    # ---- discover (community catalog) -------------------------------------

    @app.get("/discover", response_class=HTMLResponse)
    def discover(
        request: Request,
        source: str = "clawhub",
        q: str = "",
        category: str = "",
        sort: str = "relevance",
    ):
        """Community catalog. ``source`` picks between ``clawhub`` (online) and
        ``marketplaces`` (local plugin marketplaces)."""
        skills = store_mod.load_skills(cfg.db_path)
        invocations = store_mod.load_invocations(cfg.db_path)
        stats_map = usage_mod.compute_stats(invocations, skills)

        ctx: dict[str, Any] = {
            "source": source,
            "q": q,
            "category": category,
            "sort": sort,
        }

        is_hx = bool(request.headers.get("HX-Request"))

        if source == "clawhub":
            texts, _ = _interest_texts(skills, stats_map)
            # Use the user's query if they typed one; otherwise fall back to
            # their interest profile.
            query = q or ("  ".join(texts[:3]) if texts else "agentic skill")
            hits = external_mod.clawhub_search(query=query, limit=50)
            # Enrich the first 10 with download/star counts for the visible page.
            hits = external_mod.clawhub_enrich(hits, max_details=12)
            if sort == "downloads":
                hits.sort(key=lambda h: -h.downloads)
            elif sort == "stars":
                hits.sort(key=lambda h: -h.stars)
            elif sort == "installs":
                hits.sort(key=lambda h: -h.installs)
            elif sort == "name":
                hits.sort(key=lambda h: h.display_name.lower())
            # default: relevance (server order)
            ctx.update({"clawhub_hits": hits, "total": len(hits), "reachable": True})
            if not hits:
                ctx["reachable"] = external_mod.clawhub_search("claude", limit=1) != []
            template = "_discover_list.html" if is_hx else "discover.html"
            return templates.TemplateResponse(request, template, ctx)

        # Marketplaces mode
        catalog = external_mod.available(cfg)
        installed_count = len(external_mod.load_installed_ids(cfg))
        categories = sorted({p.category for p in catalog if p.category})

        texts, _ = _interest_texts(skills, stats_map)
        scored: dict[str, float] = {}
        try:
            results = external_mod.recommend(cfg, texts, k=len(catalog), user_topics=[])
            scored = {r.plugin.id: r.score for r in results}
        except Exception:
            pass

        view = catalog
        if category:
            view = [p for p in view if p.category == category]
        if q:
            ql = q.lower()
            view = [
                p
                for p in view
                if ql in p.name.lower() or ql in (p.description or "").lower()
            ]

        rows = [{"plugin": p, "score": scored.get(p.id, 0.0)} for p in view]
        if sort == "name":
            rows.sort(key=lambda r: r["plugin"].name.lower())
        elif sort == "marketplace":
            rows.sort(key=lambda r: (r["plugin"].marketplace, r["plugin"].name.lower()))
        else:
            rows.sort(key=lambda r: -r["score"])

        ctx.update(
            {
                "rows": rows,
                "categories": categories,
                "total": len(catalog),
                "installed_count": installed_count,
            }
        )
        template = "_discover_list.html" if is_hx else "discover.html"
        return templates.TemplateResponse(request, template, ctx)

    # ---- doctor ------------------------------------------------------------

    @app.get("/doctor", response_class=HTMLResponse)
    def doctor(request: Request):
        skills = store_mod.load_skills(cfg.db_path)
        findings = check_skills(skills)
        grouped: dict[str, list[Any]] = {"error": [], "warn": [], "info": []}
        for f in findings:
            grouped.setdefault(f.severity, []).append(f)
        counts = {k: len(v) for k, v in grouped.items()}
        return templates.TemplateResponse(
            request,
            "doctor.html",
            {"grouped": grouped, "counts": counts, "total": len(findings)},
        )

    return app
