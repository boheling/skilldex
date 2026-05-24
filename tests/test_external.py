"""External marketplace catalog + recommendation tests."""
from __future__ import annotations

import json

from skilldex.core import external as ext
from skilldex.core.discovery import discover


def _write_marketplace(claude_home, mkt_name, plugins):
    d = claude_home / "plugins" / "marketplaces" / mkt_name / ".claude-plugin"
    d.mkdir(parents=True, exist_ok=True)
    (d / "marketplace.json").write_text(json.dumps({"plugins": plugins}))


def test_catalog_reads_marketplaces(fake_config):
    _write_marketplace(
        fake_config.claude_home,
        "my-market",
        [
            {
                "name": "db-wizard",
                "description": "Database migration and schema management plugin.",
                "category": "database",
                "homepage": "https://example.com/db-wizard",
                "source": {"source": "url", "url": "https://github.com/x/db-wizard.git"},
            },
            {
                "name": "already-have-it",
                "description": "Hypothetical.",
                "category": "productivity",
            },
        ],
    )
    catalog = ext.load_catalog(fake_config)
    names = {p.name for p in catalog}
    assert "db-wizard" in names
    assert "already-have-it" in names

    # Filter out installed plugins
    installed_file = fake_config.claude_home / "plugins" / "installed_plugins.json"
    installed_file.parent.mkdir(parents=True, exist_ok=True)
    installed_file.write_text(
        json.dumps({"version": 2, "plugins": {"already-have-it@my-market": [{}]}})
    )
    avail = ext.available(fake_config)
    avail_names = {p.name for p in avail}
    assert "db-wizard" in avail_names
    assert "already-have-it" not in avail_names


def test_recommend_ranks_by_interest(fake_config):
    _write_marketplace(
        fake_config.claude_home,
        "my-market",
        [
            {
                "name": "deploy-guardian",
                "description": "Watch your deploys for regressions.",
                "category": "monitoring",
            },
            {
                "name": "recipe-picker",
                "description": "Suggests dinner recipes.",
                "category": "productivity",
            },
        ],
    )
    # Get user's top-used skills (from the transcript fixture)
    skills = discover(fake_config).skills
    user_interest = [
        s.search_text for s in skills if s.name in ("deploy-checker", "write-tests")
    ]
    recs = ext.recommend(fake_config, user_interest, k=2)
    assert recs, "expected at least one recommendation"
    # Deploy-related plugin should outrank recipes given deploy-checker interest
    top = recs[0].plugin.name
    assert top == "deploy-guardian", f"expected deploy-guardian first, got {top}"
