"""Build the upstream-bound branch from the fork's integration branch.

Usage (from inside the repository):

    python build_upstream_branch.py \
        --source integration/lock-kpi-evaluation \
        --branch upstream-pr/lock-kpi \
        --message "feat(examples,src): lock KPI evaluation"

What it does:
  1. Fetches upstream.
  2. Creates --branch from upstream/main in a separate worktree.
  3. Applies only the fork's changes since the merge-base, minus the fork-only
     paths in policy.py.
  4. Applies the self-contained rewrites in rewrites.py (ADR citations replaced
     by the reasoning they point to). Stops if any rewrite no longer matches.
  5. Commits with no LLM attribution, then runs the leak check.

It does not open a PR. That is a later step, taken only after review.
"""

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rewrites  # noqa: E402
from check_upstream_clean import check  # noqa: E402
from policy import pathspec_excludes  # noqa: E402


def run(*args: str, cwd: Path | None = None, input_text: str | None = None) -> str:
    return subprocess.run(
        list(args),
        cwd=cwd,
        input=input_text,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", default="integration/lock-kpi-evaluation")
    parser.add_argument("--base", default="upstream/main")
    parser.add_argument("--branch", required=True)
    parser.add_argument("--message", required=True)
    parser.add_argument(
        "--worktree",
        required=True,
        help="Empty directory for the upstream-bound worktree (outside the repo).",
    )
    args = parser.parse_args()

    worktree = Path(args.worktree)
    if worktree.exists() and any(worktree.iterdir()):
        print(f"refusing: {worktree} exists and is not empty", file=sys.stderr)
        return 2

    run("git", "fetch", "upstream", "--quiet")
    base_sha = run("git", "rev-parse", args.base).strip()
    merge_base = run("git", "merge-base", args.base, args.source).strip()
    print(f"base {args.base} = {base_sha[:10]}; fork merge-base = {merge_base[:10]}")

    # Apply the fork's own changes since the merge-base, not a diff against
    # the current upstream tip, so upstream's newer commits are not reversed.
    run("git", "worktree", "add", "-B", args.branch, str(worktree), args.base)

    patch = run(
        "git",
        "diff",
        "--binary",
        merge_base,
        args.source,
        "--",
        ".",
        *pathspec_excludes(),
    )
    if patch.strip():
        run("git", "apply", "--index", "--whitespace=nowarn", cwd=worktree, input_text=patch)
    else:
        print("no upstream-bound changes since the merge-base")

    rewrite_errors = rewrites.apply(worktree)
    if rewrite_errors:
        print("rewrites no longer match the source; fix rewrites.py:", file=sys.stderr)
        for error in rewrite_errors:
            print(f"  - {error}", file=sys.stderr)
        return 3

    run("git", "add", "-A", cwd=worktree)
    run("git", "commit", "--allow-empty", "-m", args.message, cwd=worktree)
    print(f"committed {args.branch} at {worktree}")

    findings = check(args.base, args.branch)
    if findings:
        print(f"\n{len(findings)} finding(s) to resolve before the branch is clean:")
        for finding in findings:
            print(f"  - {finding}")
        print(
            "\nNext: add the missing rewrites to rewrites.py, rebuild, and re-run "
            "check_upstream_clean.py."
        )
        return 1
    print("clean: nothing fork-only left on the branch")
    return 0


if __name__ == "__main__":
    sys.exit(main())
