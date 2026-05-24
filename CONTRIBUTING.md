# Contributing to skilldex

Thanks for helping. Skilldex is small and opinionated — please skim this before filing a PR.

## Dev setup

```bash
git clone https://github.com/MinuteMighty/skilldex.git
cd skilldex
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

The dev extras pull in pytest, mypy, ruff, and httpx (for the web test client).

## Run the tests

```bash
pytest                  # 11 tests, < 1s
pytest -x -vv           # stop on first failure, verbose
```

All tests use a synthetic `~/.claude` tree under `tests/fixtures/` built by `conftest.py`. The test suite does not touch your real `~/.claude`.

## Run it against your real data

```bash
skilldex index          # builds ~/.local/share/skilldex/skilldex.db
skilldex tui
skilldex web
```

## Style

- `ruff check .` and `ruff format .` before submitting.
- `mypy src/skilldex` (strict-ish — annotated throughout).
- Comments are rare — let identifiers speak. Explain *why* when the why isn't obvious from the code.
- Avoid adding a dependency unless it pulls its weight. `numpy` is already heavy; a second ML-scale dep should be optional.

## Architecture primer

Read [`document/docs/architecture.md`](document/docs/architecture.md) in the workspace. The short version: `core/` is pure Python + sqlite and does the work; `tui/` and `web/` are thin views. Changes to either view should land in isolation from core.

## Adding a new skill source

1. Add the discovery pair to `Config.skill_roots()` in `src/skilldex/core/config.py`.
2. Add a test fixture that includes the new layout (`tests/conftest.py`) and a test asserting `discover()` finds it.
3. Everything downstream (collisions, search, usage matching) is source-agnostic and will work.

## Adding a doctor rule

Append to `check_skills` in `src/skilldex/core/doctor.py`. Emit a `Finding` with a short `kind` slug and a human message. Add a test in `tests/test_doctor.py`.

## Adding a TUI screen or web route

TUI: extend `SkilldexApp` in `src/skilldex/tui/app.py`. Keep a single-app model — avoid unnecessary screen stacks.

Web: add a route to `src/skilldex/web/app.py` and a template under `src/skilldex/web/templates/`. HTMX is loaded from CDN; no build step.

## PR process

- One feature per PR. Split refactors into their own commits.
- Every PR should pass `pytest` and `ruff check` in CI.
- New features should include tests. Bug fixes should include a regression test.
- Describe the change in one paragraph: what, why, and how to exercise it.

## Questions

Open a GitHub Discussion, or a stub issue titled `question: …`. No Slack, no Discord (yet).
