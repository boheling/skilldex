from skilldex.core.discovery import discover
from skilldex.core.doctor import check_skills


def test_doctor_flags_collisions_and_short_descriptions(fake_config):
    result = discover(fake_config)
    findings = check_skills(result.skills)
    kinds = {f.kind for f in findings}
    assert "collision" in kinds
    assert "short-description" in kinds
