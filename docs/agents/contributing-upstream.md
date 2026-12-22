# Contributing upstream

Two remotes, two different standards:

- **`origin`** — `Derkhillege/ais-colab`, the fork. Day-to-day work, issues, and
  feature branches. Commits here record that Claude Code was used, per the
  repository's attribution habit.
- **`upstream`** — `TUDelft-CITG/ais-colab`. What reaches it carries **no LLM
  provenance**: not in the authorship, not in the commit messages, not in the
  pull request body.

This is not concealment. `docs/ATTRIBUTION.md` goes upstream and credits every
method, dataset and source the work rests on. What stays behind is the fact of
which editor produced the keystrokes, which is not a fact about the software.

## What upstream receives

Everything that documents the tool or the domain, and everything that runs it.
The split is defined once, in
`.claude/skills/ais-colab-upstream-pr/scripts/policy.py`, which is the list to
change if it ever needs to change.

Stays on the fork, because it configures how we work rather than the tool:

- `AGENTS.md`, `docs/agents/`, `docs/adr/`, `.claude/`, `.scratch/`
- `.github/workflows/upstream-clean.yml`, the fork's own leak check

Everything else goes upstream, including `docs/GLOSSARY.md`,
`docs/ATTRIBUTION.md` and `docs/euris_passage_lines.md`. Where a file cites one
of our ADRs, the upstream copy carries the reasoning instead, because upstream
has no `docs/adr/`.

## Dependencies follow the same test

Ask who needs it, not who installed it:

- **The tool needs it** — it is a project dependency. Declare it in
  `pyproject.toml` or `.devcontainer/Dockerfile`, and let it go upstream.
  `p7zip-full` is one: `src/ais_shader/preprocessing.py` needs the `7z` tool to
  read encrypted archives, and `tests/test_encrypted_zip.py` fails without it.
- **Only an agent needs it** — it is not a project dependency, whatever it is
  convenient to install. `gh` is one: the issue tracker runs on it, the tool
  never calls it. It belongs in the developer's local devcontainer, which is
  outside this repository.

The repository's own `.devcontainer/` is the declared, portable environment and
travels upstream, so anything added there is a claim that the software needs it.
The developer runs a local devcontainer that is not in this repository, which is
where agent tooling goes.

## How an upstream PR is made

Upstream cannot take branches from us, so each PR is opened from a branch on the
fork. The branch is built by script and never edited by hand. The full procedure
is the `ais-colab-upstream-pr` skill in `.claude/skills/`. In short:

1. `build_upstream_branch.py` builds the branch from `upstream/main`, applies
   the fork's changes minus the fork-only paths, and applies the ADR rewrites.
2. `check_upstream_clean.py` must print `clean` before the PR is opened.
3. The fork's `upstream-clean` workflow runs the same build and check on every
   push to the integration branch, so a bad rewrite fails on the fork first.
4. The PR body names the change and its evidence, and nothing about tooling.

The check looks for fork-only paths, ADR numbers and agent-doc references in the
diff, and for any LLM attribution in the commit messages.

## Commit messages

No attribution lines in commits or PR bodies: no `Co-Authored-By`, no
"Generated with", no Claude or Anthropic. The `commit-msg` hook in `.githooks/`
refuses them. Enable it once per clone:

```bash
git config core.hooksPath .githooks
```

## The tool stands alone

The deliverable runs without any LLM service. See
[ADR-0004](../adr/0004-the-tool-runs-without-an-llm-service.md): no LLM at
runtime, no LLM dependency in `pyproject.toml`, no network call to a model
provider in any code path. An LLM is a development aid here, never a component.
