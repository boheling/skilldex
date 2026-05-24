from skilldex.core.discovery import discover
from skilldex.core.embed import HashEmbedder
from skilldex.core.search import build_index, search
from skilldex.core.store import save_skills


def test_search_returns_matching_skill(fake_config):
    result = discover(fake_config)
    save_skills(fake_config.db_path, result.skills, result.sources)
    built = build_index(fake_config.db_path, result.skills, embedder=HashEmbedder())
    assert built == len(result.skills)

    hits = search(fake_config.db_path, "verify a deploy", k=3, embedder=HashEmbedder())
    assert hits, "expected at least one hit"
    top_ids = [h.skill_id for h in hits]
    assert any("deploy-checker" in i for i in top_ids)


def test_search_incremental_cache(fake_config):
    result = discover(fake_config)
    save_skills(fake_config.db_path, result.skills, result.sources)
    # first run builds all
    first = build_index(fake_config.db_path, result.skills, embedder=HashEmbedder())
    # second run should build nothing (cache hit by content_hash)
    second = build_index(fake_config.db_path, result.skills, embedder=HashEmbedder())
    assert first > 0 and second == 0
