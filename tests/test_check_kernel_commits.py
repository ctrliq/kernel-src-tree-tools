"""Regression tests for check_kernel_commits.py and alternate commit sources.

The commit-source feature (PR: "pick from alternate commit sources") records
picks outside mainline with 'commit -' + 'commit-source[-sha]' provenance tags.
This file pins that the checker — which anchors on '^commit <40 hex>' and is
unchanged by the feature — treats those commits correctly:

- a source-only pick has no mainline anchor and is skipped (no NOTFOUND
  findings for its commit-source-sha),
- the 'commit-source-sha <sha>' line is never misread as a 'commit <sha>'
  anchor,
- a commit carrying both the mainline anchor and the provenance tags is still
  checked against its mainline sha.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = str(Path(__file__).resolve().parent.parent / "check_kernel_commits.py")

SUCCESS_STDOUT = "All referenced commits exist upstream and have no Fixes: tags."

# A sha that exists in no ref; used to prove checks still run when they should.
UNKNOWN_SHA = "b" * 40


def _git(repo_dir, *args):
    subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def ckc_env(tmp_path, monkeypatch):
    """A git repo with a 'kernel-mainline' branch holding one upstream commit,
    plus base/pr branches, and the imported check_kernel_commits module."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "kernel-mainline")
    _git(repo_dir, "config", "user.name", "Upstream")
    _git(repo_dir, "config", "user.email", "upstream@example.com")

    (repo_dir / "f.txt").write_text("v1\n")
    _git(repo_dir, "add", "f.txt")
    _git(repo_dir, "commit", "-q", "-m", "upstream: fix something")
    upstream_sha = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    _git(repo_dir, "checkout", "-q", "-b", "base")
    _git(repo_dir, "checkout", "-q", "-b", "pr")

    def add_pr_commit(msg):
        (repo_dir / "g.txt").write_text("v2\n")
        _git(repo_dir, "add", "g.txt")
        _git(repo_dir, "commit", "-q", "-m", msg)

    # The checkout's kt package and sibling script modules must win over any
    # installed copies.
    sys.path.insert(0, str(Path(SCRIPT_PATH).resolve().parent))
    if "check_kernel_commits" in sys.modules:
        del sys.modules["check_kernel_commits"]
    spec = importlib.util.spec_from_file_location("check_kernel_commits", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    yield mod, repo_dir, upstream_sha, add_pr_commit

    if "check_kernel_commits" in sys.modules:
        del sys.modules["check_kernel_commits"]


def _run(mod, monkeypatch, repo_dir):
    argv = [
        "check_kernel_commits.py",
        "--repo",
        str(repo_dir),
        "--pr_branch",
        "pr",
        "--base_branch",
        "base",
        "--upstream-ref",
        "kernel-mainline",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    mod.main()


def test_source_only_pick_is_skipped_cleanly(ckc_env, monkeypatch, capsys):
    """A pick from an alternate source (no mainline counterpart) records
    'commit -' and its provenance tags; the checker must not treat the
    commit-source-sha as a mainline reference (it is not in mainline) and
    report NOTFOUND, nor find anything else wrong with the commit."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira LE-1\ncve CVE-2026-1234\ncommit -\n"
        f"commit-source centos-stream-9\ncommit-source-sha {upstream_sha}\n\nbody\n"
    )

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert captured.out.strip() == SUCCESS_STDOUT
    assert "NOTFOUND" not in captured.out


def test_commit_source_sha_line_is_not_a_mainline_anchor(ckc_env, monkeypatch, capsys):
    """'commit-source-sha <40 hex>' must never be picked up by the
    '^commit\\s+<40 hex>' anchor regex (the hyphen in the tag name guards
    it); a sha that does not exist in mainline recorded there must not
    produce NOTFOUND findings."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira LE-1\ncommit -\ncommit-source linux-6.12.y\n"
        f"commit-source-sha {UNKNOWN_SHA}\n\nbody\n"
    )

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert captured.out.strip() == SUCCESS_STDOUT
    assert "NOTFOUND" not in captured.out


def test_mainline_anchor_still_checked_with_source_tags(ckc_env, monkeypatch, capsys):
    """A pick that knows both its mainline counterpart and its source keeps
    its mainline anchor on the 'commit' line; the checker must still verify
    it (here: an anchor that does not exist in the upstream ref reports
    NOTFOUND)."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira LE-1\ncommit {UNKNOWN_SHA}\n"
        f"commit-source linux-6.12.y\ncommit-source-sha {upstream_sha}\n\nbody\n"
    )

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert "NOTFOUND" in captured.out
    assert UNKNOWN_SHA[:12] in captured.out


def test_mainline_sha_repeated_in_stable_body_is_reported_once(ckc_env, monkeypatch, capsys):
    """Stable commits often open with 'commit <sha> upstream.', repeating the
    sha on the 'commit' tag line; its findings must not be printed twice."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira LE-1\ncommit-source linux-6.12.y\ncommit-source-sha {upstream_sha}\n"
        f"commit {UNKNOWN_SHA}\n\ncommit {UNKNOWN_SHA} upstream.\n\nbody\n"
    )

    _run(mod, monkeypatch, repo_dir)

    assert capsys.readouterr().out.count("[NOTFOUND]") == 1
