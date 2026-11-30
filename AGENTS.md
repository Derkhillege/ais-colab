# AGENTS.md

Guidance for coding agents working in this repository.

## Tests

```bash
uv run pytest tests/
```

**The suite is green when the environment is right.** No test in this repo
fails for a reason in this repo. Two conditions:

- **`p7zip` on PATH**, or the two `test_encrypted_zip.py` tests fail with a
  `RuntimeError` naming the missing `7z` tool. It is a project dependency,
  declared in `.devcontainer/Dockerfile`. Installing it needs root, so a
  container that lacks it is a human step, not something to fix in a session.
- **An environment matching `uv.lock`** (pandas 2.3.x, pyarrow 22.x). A venv
  carrying pandas 3.x / pyarrow 26.x fails three tests in `test_csv.py` and one
  in `test_ndjson.py` with `pyarrow.lib.ArrowInvalid: Could not convert
  <object object ...>`. That is dependency drift, not a bug. Check with:

```bash
uv run python -c "import pandas, pyarrow; print(pandas.__version__, pyarrow.__version__)"
```

Measured on a lock-matching venv without `p7zip`: **228 passed, 2 failed, 4
xfailed**, the two failures being the `7z` ones above. Treat any other failure
as yours.

`compile_and_test.sh` is for Snellius only. It opens with `module load`, which
does not exist in the devcontainer, so it exits on its first line here.

**The running container is not built from this repository.** The developer uses
a local devcontainer that is not checked in, so `.devcontainer/` here is the
declared, portable environment rather than a description of the live one. Check
what is actually on PATH instead of inferring it from that file, and do not add
agent tooling to it — see
[`docs/agents/contributing-upstream.md`](docs/agents/contributing-upstream.md).

## Constraint

The tool runs without an LLM service — no model dependency, no model call in
any code path. See
[`docs/adr/0004-the-tool-runs-without-an-llm-service.md`](docs/adr/0004-the-tool-runs-without-an-llm-service.md).

## Agent skills

### Issue tracker

GitHub is the single source of truth: issues on `Derkhillege/ais-colab`
(`origin`), where a spec is an issue and its tickets are that issue's
sub-issues. Nothing about intent or state lives on the developer machine.
Upstream's tracker is read-only input, never a destination. See
[`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md).

### Triage labels

The five canonical triage roles, as real GitHub labels. See
[`docs/agents/triage-labels.md`](docs/agents/triage-labels.md).

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See
[`docs/agents/domain.md`](docs/agents/domain.md).

## Contributing upstream

`upstream` is `TUDelft-CITG/ais-colab`, and what reaches it carries no LLM
provenance. See
[`docs/agents/contributing-upstream.md`](docs/agents/contributing-upstream.md).

## Network

A blocked host is a human step, not a container rebuild. Required hosts and how
to tell a block from a rate limit:
[`docs/agents/network.md`](docs/agents/network.md).
