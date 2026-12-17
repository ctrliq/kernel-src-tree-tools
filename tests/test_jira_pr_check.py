"""Tests for jira_pr_check.py — the kernel-src-tree JIRA PR validation entry point.

jira_pr_check.py runs in kernel-src-tree's validate-kernel-commits-comment
workflow against arbitrary PR commits; these tests exercise main() against a
real temporary git repo with the JIRA connection faked out.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = str(Path(__file__).resolve().parent.parent / "jira_pr_check.py")

MAINLINE_SHA = "2abd5287f08319fa35764566b15c6e22cb1068db"


def _git(repo_dir, *args):
    subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def jpc_env(tmp_path, monkeypatch):
    """A git repo standing in for kernel-src-tree (base/target/pr branches),
    and the imported jira_pr_check module with JIRA faked out."""
    repo_dir = tmp_path / "kernel-src-tree"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "base")
    _git(repo_dir, "config", "user.name", "Backporter")
    _git(repo_dir, "config", "user.email", "backporter@ciq.com")
    (repo_dir / "f.txt").write_text("v1\n")
    _git(repo_dir, "add", "f.txt")
    _git(repo_dir, "commit", "-q", "-m", "base commit")

    _git(repo_dir, "checkout", "-q", "-b", "target")
    _git(repo_dir, "checkout", "-q", "-b", "pr")

    def add_pr_commit(msg):
        (repo_dir / "g.txt").write_text("v2\n")
        _git(repo_dir, "add", "g.txt")
        _git(repo_dir, "commit", "-q", "-m", msg)

    # The checkout's kt package and the sibling script modules must win over
    # any installed copies.
    sys.path.insert(0, str(Path(SCRIPT_PATH).resolve().parent))
    if "jira_pr_check" in sys.modules:
        del sys.modules["jira_pr_check"]
    spec = importlib.util.spec_from_file_location("jira_pr_check", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # JIRA is faked: the credentials only need to exist for main()'s env
    # checks; no ticket in these tests starts with VULN-, so jira.issue()
    # is never reached.
    monkeypatch.setattr(mod, "JIRA", lambda server, basic_auth: object())
    monkeypatch.setenv("JIRA_URL", "https://jira.example.com")
    monkeypatch.setenv("JIRA_API_USER", "user@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "token")

    yield mod, repo_dir, add_pr_commit

    if "jira_pr_check" in sys.modules:
        del sys.modules["jira_pr_check"]


def _run(mod, monkeypatch, repo_dir):
    argv = [
        "jira_pr_check.py",
        "--kernel-src-tree",
        str(repo_dir),
        "--merge-target",
        "target",
        "--pr-branch",
        "pr",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    mod.main()


def test_unparseable_commit_does_not_abort_report(jpc_env, monkeypatch, capsys):
    """One commit whose header cannot be parsed (empty commit message) must
    not abort the whole JIRA report; the remaining commits are still checked
    and the parse problem surfaces as a warning in the report.

    Also a regression for the debug print: the workflow captures the whole
    output (2>&1) into the PR comment, and `print(commit_header)` dumped the
    full dataclass repr of every commit header into it.
    """
    mod, repo_dir, add_pr_commit = jpc_env
    add_pr_commit(f"good: backport\n\njira LE-1\ncommit {MAINLINE_SHA}\n\nbody\n")
    # Empty commit message: from_commit_body('') raises, which used to
    # abort the whole report before the per-commit guard.
    _git(repo_dir, "commit", "-q", "--allow-empty", "--allow-empty-message", "-m", "")

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert "JIRA PR Check Results" in captured.out  # report was produced
    assert "Checked 2 commit(s) total" in captured.out  # both commits seen
    assert "⚠️ Warnings:" in captured.out  # parse problem surfaced
    assert "Could not parse commit header" in captured.err
    # no dataclass dump in the PR comment
    assert "CommitHeader(" not in captured.out
    assert "jira=LE-1" not in captured.out


def test_clean_commits_report_no_issues(jpc_env, monkeypatch, capsys):
    mod, repo_dir, add_pr_commit = jpc_env
    add_pr_commit(f"good: backport\n\njira LE-1\ncommit {MAINLINE_SHA}\n\nbody\n")

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert "No issues found" in captured.out
    assert "CommitHeader(" not in captured.out
