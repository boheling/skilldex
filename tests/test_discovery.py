from skilldex.core.discovery import discover


def test_discover_finds_all_sources(fake_config):
    result = discover(fake_config)
    labels = {s.source.label for s in result.skills}
    assert "user" in labels
    assert "plugin:gstack" in labels
    assert "project" in labels


def test_discover_reports_collisions(fake_config):
    result = discover(fake_config)
    assert "deploy-checker" in result.collisions
    assert len(result.collisions["deploy-checker"]) == 2


def test_discover_parses_description_and_triggers(fake_config):
    result = discover(fake_config)
    by_name = {s.name: s for s in result.skills if s.source.label == "user"}
    dc = by_name["deploy-checker"]
    assert "readable summary" in dc.description
    assert "use when" in dc.trigger_text.lower()


def test_discover_reclassifies_nested_skills_as_pack(fake_config):
    """Regression: skills nested under ~/.claude/skills/<pack>/ belong to <pack>, not user."""
    result = discover(fake_config)
    by_label: dict[str, list[str]] = {}
    for s in result.skills:
        by_label.setdefault(s.source.label, []).append(s.name)

    assert "health" in by_label.get("pack:gstack", []), (
        "gstack/health/SKILL.md should reclassify to pack:gstack, not user"
    )
    assert "gstack-ship" in by_label.get("pack:gstack", []), (
        "skills under gstack/.agents/skills/ should also be pack:gstack"
    )
    # Plain user skills shouldn't get swept in
    assert "deploy-checker" in by_label.get("user", [])


def test_discover_follows_symlinks(fake_config):
    """Regression: skills symlinked into ~/.claude/skills (e.g. innoforge-*) must be found."""
    result = discover(fake_config)
    user_names = {s.name for s in result.skills if s.source.label == "user"}
    assert "linked-skill" in user_names, (
        "symlinked skill dirs were invisible to rglob; discovery now uses "
        "os.walk(followlinks=True)"
    )
