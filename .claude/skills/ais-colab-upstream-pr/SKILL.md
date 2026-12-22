---
name: ais-colab-upstream-pr
description: Prepare and check an upstream-bound pull request for TUDelft-CITG/ais-colab from this fork. Use when asked to contribute to upstream, build the upstream branch, check a branch for fork-only content, or open a PR to upstream. Differs from mattpocock-skills:pr in that upstream commits and PR bodies carry no LLM attribution, and the upstream branch is built by script, never hand-edited.
---

# ais-colab-upstream-pr

Repo-local skill for this fork only. It lives in `.claude/skills/`, which is
fork-only and never reaches upstream.

## The rule

Upstream receives the tool and the domain documentation. It does not receive
our way of working. The split is defined once, in `scripts/policy.py`:

- **Stays on the fork:** `AGENTS.md`, `docs/agents/`, `docs/adr/`, `.claude/`,
  `.scratch/`, and `.github/workflows/upstream-clean.yml`.
- **Goes upstream:** everything else, including `docs/GLOSSARY.md`,
  `docs/ATTRIBUTION.md` and `docs/euris_passage_lines.md`.
- **No LLM provenance upstream:** no `Co-Authored-By` trailer, no "Generated
  with" line, and no mention of Claude or Anthropic in commits, diffs or PR
  bodies. This overrides the default attribution Claude Code adds. `AGENTS.md`
  sets this rule for upstream contributions.
- **ADR citations are rewritten, not dropped.** Each one becomes the reasoning
  it pointed to, so the code reads on its own. The rewrites are in
  `scripts/rewrites.py`.

## Steps

Run from the repository root. The upstream branch is always built from
`integration/lock-kpi-evaluation`, never edited by hand.

1. **Fetch upstream.** `git fetch upstream`
2. **Build the branch.**
   ```
   python3 .claude/skills/ais-colab-upstream-pr/scripts/build_upstream_branch.py \
       --source integration/lock-kpi-evaluation \
       --branch upstream-pr/<topic> \
       --message "<neutral conventional-commit subject>" \
       --worktree <empty directory outside the repo>
   ```
   The builder applies the fork's changes since the merge-base, minus the
   fork-only paths; applies `rewrites.py`; commits; and runs the leak check.
   Exit 3 means a rewrite no longer matches the source. Fix `rewrites.py`, not
   the branch, then rebuild.
3. **Check it.** `python3 .claude/skills/ais-colab-upstream-pr/scripts/check_upstream_clean.py --base upstream/main --head upstream-pr/<topic>`
   Must print `clean`.
4. **Verify the code.** In the build worktree: `uv sync --locked` then
   `uv run pytest tests/`. Expected: all pass, 4 xfailed.
5. **Review the diff.** Use `mattpocock-skills:code-review` against the
   upstream base. Read the diff yourself as well: a reviewer will see only the
   diff.
6. **Push to the fork, then ask.** Push the branch to `origin` (the fork). Do
   not open an upstream PR until the user has reviewed the branch and said so.
7. **Open a draft PR** only after that go-ahead, with `--repo TUDelft-CITG/ais-colab`
   and `--head Derkhillege:<branch>` set explicitly. The body describes the
   change and the verification, and carries no attribution line.

## Enforcement

Two layers. Neither is optional.

- **Locally:** `check_upstream_clean.py` before any PR.
- **On the fork:** `.github/workflows/upstream-clean.yml` runs the builder and
  the checker on every push to `integration/lock-kpi-evaluation`. A workflow on
  an upstream-bound branch would not run, because that branch is built from
  upstream and does not carry the workflow file, so the check runs where the
  workflow exists.

## Adding a rewrite

Add an entry to `REWRITES` in `scripts/rewrites.py` as
`(path, old, new)`. `old` must occur exactly once in the file, and it should
be the smallest unique text that covers the citation. Rebuild, then run the
checker.

## Relation to the matt skills

This skill follows the matt skills where they fit: `code-review` for review,
`tdd` for the checker's tests, `domain-modeling` for glossary terms, and `pr`
for the body's structure. It deviates in one place: Claude Code's default
attribution lines are left out of upstream commits and PR bodies, because
`AGENTS.md` requires upstream to carry no LLM provenance. The skill is named
distinctly so an agent reloading skills does not confuse the two.
