"""Tests for the upstream-PR scripts, run against throwaway git repositories."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from build_upstream_branch import main as build_main  # noqa: E402
from check_upstream_clean import check  # noqa: E402
from policy import is_fork_only  # noqa: E402


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """A repo with an 'upstream/main' ref and a fork integration branch ahead of it."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "test")
    git(root, "config", "user.email", "test@example.invalid")
    monkeypatch.chdir(root)  # the scripts run git in the current directory
    commit(root, "upstream base", {"src/a.py": "x = 1\n"})
    git(root, "update-ref", "refs/remotes/upstream/main", "HEAD")
    git(root, "checkout", "-q", "-b", "integration")
    commit(
        root,
        "fork work",
        {
            "src/a.py": "x = 1\n# lock comment\n",
            "AGENTS.md": "fork only\n",
            "docs/adr/0001-x.md": "adr\n",
            "docs/agents/domain.md": "agents\n",
        },
    )
    return root


def test_fork_only_paths_are_recognised():
    assert is_fork_only("AGENTS.md")
    assert is_fork_only("docs/adr/0002-y.md")
    assert is_fork_only("docs/agents/domain.md")
    assert is_fork_only(".claude/skills/x/SKILL.md")
    assert is_fork_only(".githooks/commit-msg")
    assert not is_fork_only("docs/GLOSSARY.md")
    assert not is_fork_only("src/ais_shader/locks.py")


def test_clean_branch_passes(repo: Path):
    git(repo, "checkout", "-q", "-b", "clean", "upstream/main")
    commit(repo, "feat: a clean change", {"src/b.py": "y = 2\n"})
    assert check("upstream/main", "clean") == []


def test_fork_only_path_is_flagged(repo: Path):
    git(repo, "checkout", "-q", "-b", "leaky", "upstream/main")
    commit(repo, "feat: leaks", {"AGENTS.md": "fork only\n"})
    findings = check("upstream/main", "leaky")
    assert any("fork-only path in diff: AGENTS.md" in f for f in findings)


def test_adr_citation_in_added_line_is_flagged(repo: Path):
    git(repo, "checkout", "-q", "-b", "cites", "upstream/main")
    commit(repo, "feat: cites", {"src/c.py": "# per ADR-0002, we do this\n"})
    findings = check("upstream/main", "cites")
    assert any("src/c.py:1" in f for f in findings)


def test_llm_attribution_in_commit_message_is_flagged(repo: Path):
    git(repo, "checkout", "-q", "-b", "attrib", "upstream/main")
    commit(
        repo,
        "feat: attributed\n\nCo-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>",
        {"src/d.py": "z = 3\n"},
    )
    findings = check("upstream/main", "attrib")
    assert any(f.startswith("commit ") and "in message" in f for f in findings)


def test_builder_keeps_fork_only_paths_out(repo: Path, tmp_path: Path, monkeypatch):
    monkeypatch.chdir(repo)
    worktree = tmp_path / "upstream-wt"
    import rewrites
    monkeypatch.setattr(rewrites, "REWRITES", [("src/a.py", "x = 1", "x = 2")])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_upstream_branch.py",
            "--source",
            "integration",
            "--base",
            "upstream/main",
            "--branch",
            "upstream-pr/test",
            "--message",
            "feat: test build",
            "--worktree",
            str(worktree),
        ],
    )
    # The builder fetches upstream; in the throwaway repo that is a no-op ref.
    monkeypatch.setattr(
        "build_upstream_branch.run",
        _run_without_fetch(),
    )
    assert build_main() == 0
    listed = git(repo, "ls-tree", "-r", "--name-only", "upstream-pr/test").splitlines()
    assert "src/a.py" in listed
    assert git(repo, "show", "upstream-pr/test:src/a.py").startswith("x = 2")
    assert "AGENTS.md" not in listed
    assert not any(p.startswith("docs/adr/") for p in listed)
    assert not any(p.startswith("docs/agents/") for p in listed)
    assert check("upstream/main", "upstream-pr/test") == []


def _run_without_fetch():
    from build_upstream_branch import run as real_run

    def run(*args, **kwargs):
        if args[:2] == ("git", "fetch"):
            return ""
        return real_run(*args, **kwargs)

    return run
