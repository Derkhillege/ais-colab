"""Fail if a branch's diff against upstream carries fork-only content.

Usage (from inside the repository):

    python check_upstream_clean.py --base upstream/main --head <branch>

Exit 0 when clean, 1 with a list of findings otherwise. The same check runs
locally in the skill and in the fork's GitHub Action, so a bad branch cannot
look green in one place and red in the other.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from policy import (  # noqa: E402
    FORBIDDEN_COMMIT_PATTERNS,
    FORBIDDEN_DIFF_PATTERNS,
    is_fork_only,
)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def changed_paths(base: str, head: str) -> list[str]:
    return git("diff", "--name-only", base, head).splitlines()


def added_lines(base: str, head: str):
    """Yield (path, line_number, text) for every added line in base..head."""
    path, lineno = None, 0
    hunk = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
    for raw in git("diff", "-U0", base, head).splitlines():
        if raw.startswith("+++ b/"):
            path = raw[len("+++ b/") :]
        elif raw.startswith("@@"):
            m = hunk.match(raw)
            lineno = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            if path is not None:
                yield path, lineno, raw[1:]
            lineno += 1


def commit_messages(base: str, head: str):
    """Yield (sha, message) for each commit in base..head."""
    out = git("log", "--format=%H%x1f%B%x1e", f"{base}..{head}")
    for record in out.split("\x1e"):
        if not record.strip():
            continue
        sha, _, message = record.strip("\n").partition("\x1f")
        yield sha.strip(), message


def check(base: str, head: str) -> list[str]:
    findings: list[str] = []

    for path in changed_paths(base, head):
        if is_fork_only(path):
            findings.append(f"fork-only path in diff: {path}")

    for path, lineno, text in added_lines(base, head):
        if is_fork_only(path):
            continue  # already reported above as a path finding
        for pattern in FORBIDDEN_DIFF_PATTERNS:
            if pattern.search(text):
                findings.append(
                    f"{path}:{lineno}: forbidden {pattern.pattern!r}: {text.strip()[:120]}"
                )
                break

    for sha, message in commit_messages(base, head):
        for pattern in FORBIDDEN_COMMIT_PATTERNS:
            if pattern.search(message):
                findings.append(
                    f"commit {sha[:10]}: forbidden {pattern.pattern!r} in message"
                )
                break

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="upstream/main")
    parser.add_argument("--head", required=True)
    args = parser.parse_args()

    findings = check(args.base, args.head)
    if not findings:
        print(f"clean: {args.head} carries nothing fork-only against {args.base}")
        return 0
    print(f"NOT clean: {len(findings)} finding(s) in {args.head} vs {args.base}")
    for finding in findings:
        print(f"  - {finding}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
