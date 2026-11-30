# Contributing upstream

Two remotes, two different standards:

- **`origin`** — `Derkhillege/ais-colab`, the fork. Day-to-day work, issues, and
  feature branches. Commits here record that Claude Code was used, per the
  repository's attribution habit.
- **`upstream`** — `TUDelft-CITG/ais-colab`. What reaches it carries **no LLM
  provenance**: not in the authorship, not in the commit messages, not in the
  pull request body.

This is not concealment. `ATTRIBUTION.md` goes upstream and credits every
method, dataset and source the work rests on. What stays behind is the fact of
which editor produced the keystrokes, which is not a fact about the software.

## What upstream receives

Goes upstream, because it documents the domain or discharges a licensing
obligation:

- `GLOSSARY.md`, `docs/adr/`, `ATTRIBUTION.md`, `docs/euris_passage_lines.md`
- `src/`, `tests/`, and the rest of the code

Stays on the fork, because it configures agents rather than the tool:

- `AGENTS.md`, `docs/agents/`, `.claude/`, `.scratch/`

## Procedure

Start from upstream, so no fork history rides along:

```bash
git fetch upstream
git switch -c contrib/<feature> upstream/main
git merge --squash <feature-branch>
git restore --staged --worktree AGENTS.md docs/agents/ 2>/dev/null || true
git rm -r --cached --ignore-unmatch AGENTS.md docs/agents/
```

Write the commit message yourself, describing the change and its rationale:

```bash
git commit
```

## The gate

Before pushing, prove the branch is clean. Each command returns nothing:

```bash
git log upstream/main..HEAD --format='%an <%ae>%n%B' | grep -iE 'claude|anthropic|co-authored-by|generated with'
git diff upstream/main..HEAD --name-only | grep -E '^(AGENTS\.md|docs/agents/|\.claude/|\.scratch/)'
```

Output from either one means the branch is not ready. Fix it before the push,
because a published commit message cannot be withdrawn — see the force-push
that followed a spec reaching `origin` in November 2026.

Then push the branch to the fork and open the pull request against upstream,
with a body that names the change and its evidence and nothing about tooling.

## The tool stands alone

The deliverable runs without any LLM service. See
[ADR-0004](../adr/0004-the-tool-runs-without-an-llm-service.md): no LLM at
runtime, no LLM dependency in `pyproject.toml`, no network call to a model
provider in any code path. An LLM is a development aid here, never a component.
