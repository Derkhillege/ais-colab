"""Single source of truth for what stays on the fork and what may reach upstream.

Read by build_upstream_branch.py and check_upstream_clean.py. Change the lists
here, not in the scripts, so the builder and the checker cannot disagree.
"""

import re

# Paths that configure our way of working. Never upstream-bound.
FORK_ONLY_PATHS = (
    "AGENTS.md",
    "docs/agents/",
    "docs/adr/",
    ".claude/",
    ".scratch/",
    ".github/workflows/upstream-clean.yml",
    ".githooks/",
)

# Text that must not appear in an upstream-bound diff's added lines.
# ADR numbers, our agent docs, our tooling, and LLM provenance.
FORBIDDEN_DIFF_PATTERNS = (
    re.compile(r"ADR-?\d{4}"),
    re.compile(r"\bADR\b"),
    re.compile(r"docs/adr"),
    re.compile(r"docs/agents"),
    re.compile(r"AGENTS\.md"),
    re.compile(r"\.claude\b"),
    re.compile(r"\bClaude\b"),
    re.compile(r"\bAnthropic\b"),
    re.compile(r"Co-Authored-By", re.IGNORECASE),
    re.compile(r"Generated with", re.IGNORECASE),
)

# Commit messages on an upstream-bound branch carry no LLM provenance either.
FORBIDDEN_COMMIT_PATTERNS = (
    re.compile(r"\bClaude\b"),
    re.compile(r"Co-Authored-By", re.IGNORECASE),
    re.compile(r"Generated with", re.IGNORECASE),
)


def is_fork_only(path: str) -> bool:
    return any(
        path == p or (p.endswith("/") and path.startswith(p)) for p in FORK_ONLY_PATHS
    )


def pathspec_excludes() -> list[str]:
    """Git pathspec that keeps everything except the fork-only paths."""
    return [f":(exclude){p}" for p in FORK_ONLY_PATHS]
