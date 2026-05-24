from skilldex.core.discovery import discover
from skilldex.core.usage import compute_stats, match_invocations, scan_sessions


def test_scan_sessions_finds_skill_calls(fake_config):
    invs = scan_sessions(fake_config)
    names = [i.skill_name for i in invs]
    assert "deploy-checker" in names
    assert "write-tests" in names
    # non-Skill tool_uses must be ignored
    assert "NotASkill" not in names


def test_match_invocations_resolves_unique_and_priority(fake_config):
    skills = discover(fake_config).skills
    invs = match_invocations(scan_sessions(fake_config), skills)
    by_name = {i.skill_name: i for i in invs}

    # write-tests is unique → matched
    assert by_name["write-tests"].skill_id is not None

    # deploy-checker has a collision; priority resolver picks user > plugin
    dc = by_name["deploy-checker"]
    assert dc.skill_id == "user:deploy-checker", (
        "priority resolver should pick the user-source copy when names collide"
    )

    # nonexistent → still unresolved
    assert by_name["nonexistent-skill"].skill_id is None


def test_scan_captures_slash_command_string_content(fake_config):
    """Regression: user entries whose ``message.content`` is a plain string
    (with ``<command-name>/foo</command-name>``) must be captured as invocations."""
    names = [i.skill_name for i in scan_sessions(fake_config)]
    assert "runbook" in names, (
        "slash-command entries store content as a string, not a block list"
    )


def test_compute_stats_buckets_by_window(fake_config):
    skills = discover(fake_config).skills
    invs = match_invocations(scan_sessions(fake_config), skills)
    stats = compute_stats(invs, skills)
    wt = next(s for s in skills if s.name == "write-tests" and s.source.label == "user")
    wt_stats = stats[wt.id]
    # two invocations: one 1d ago, one 20d ago
    assert wt_stats.total == 2
    assert wt_stats.last_7d == 1
    assert wt_stats.last_30d == 2
