from typer.testing import CliRunner

from skilldex.cli import app
from skilldex.core import config as config_mod


def test_cli_index_and_search(fake_config, monkeypatch):
    # point the CLI's config loader at our fake config
    monkeypatch.setattr(config_mod, "load", lambda: fake_config)
    runner = CliRunner()

    result = runner.invoke(app, ["index"])
    assert result.exit_code == 0, result.output
    assert "skills across" in result.output

    result = runner.invoke(app, ["search", "verify a deploy"])
    assert result.exit_code == 0, result.output
    assert "deploy-checker" in result.output

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["stats"])
    assert result.exit_code == 0, result.output


def test_cli_web_app_factory(fake_config):
    # exercise the FastAPI factory without binding a port
    from fastapi.testclient import TestClient

    from skilldex.core import discovery as discovery_mod
    from skilldex.core import search as search_mod
    from skilldex.core import store as store_mod
    from skilldex.core.embed import HashEmbedder
    from skilldex.web.app import create_app

    result = discovery_mod.discover(fake_config)
    store_mod.save_skills(fake_config.db_path, result.skills, result.sources)
    search_mod.build_index(fake_config.db_path, result.skills, embedder=HashEmbedder())

    client = TestClient(create_app(fake_config))

    for path in ("/", "/skills", "/search", "/analytics", "/doctor"):
        r = client.get(path)
        assert r.status_code == 200, f"{path} -> {r.status_code}"

    r = client.get("/search", params={"q": "verify a deploy"})
    assert r.status_code == 200
    assert "deploy-checker" in r.text
