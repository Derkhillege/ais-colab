# AGENTS.md

Guidance for coding agents working in this repository.

## Environment

`uv.lock` is authoritative. Install with:

```bash
uv sync --locked
```

That installs the exact recorded dependency set, fails instead of re-resolving
when the lock is stale, and — because `pyproject.toml` sets
`[tool.uv] package = true` — already installs this project in editable mode and
compiles the CGAL extension.

**Never run a bare `uv pip install -e .` as the first install.** `uv pip install`
resolves from `pyproject.toml`, never from `uv.lock`, and `pyproject.toml`
declares only lower bounds. Into an environment that already holds the locked
set that is harmless; into an empty one it resolves the floors to the newest
releases and installs pandas 3.x and pyarrow 26.x. Measured: a fresh venv plus
`uv pip install -e .` yields pandas 3.1.2 / pyarrow 26.0.1 and the four failures
below, where `uv sync --locked` yields 2.3.3 / 22.0.0 and a green suite. The
README keeps the command with `--no-deps` to show the repository is
pip-installable; the flag is load-bearing.

The symptom, if the dependency set is wrong: three tests in `tests/test_csv.py`
and one in `tests/test_ndjson.py` fail with
`pyarrow.lib.ArrowInvalid: Could not convert <object object ...>`, and both
`ais-shader convert csv` and `ais-shader convert ndjson` die before writing
anything. Check with:

```bash
uv run python -c "import pandas, pyarrow; print(pandas.__version__, pyarrow.__version__)"
```

Moving to newer dependencies is deliberate work: `uv lock --upgrade`, fix what
breaks, commit the lock.

## Agent skills

### Issue tracker

Issues and specs live as markdown files under `.scratch/<feature-slug>/` in this repo. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles, under their default names, recorded as a `Status:` line in each issue file. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
