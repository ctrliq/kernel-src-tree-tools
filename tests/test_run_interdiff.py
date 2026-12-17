"""Tests for run_interdiff.py's alternate-source handling.

run_interdiff.py fetches objects for commit-source references; these tests
pin the fallback behavior when the source label cannot be resolved.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = str(Path(__file__).resolve().parent.parent / "run_interdiff.py")

MAINLINE_SHA = "2abd5287f08319fa35764566b15c6e22cb1068db"


def _git(repo_dir, *args):
    subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def interdiff_env(tmp_path, monkeypatch):
    """A git repo with a mainline/base/pr structure and the imported
    run_interdiff module with interdiff itself stubbed out."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "kernel-mainline")
    _git(repo_dir, "config", "user.name", "Upstream")
    _git(repo_dir, "config", "user.email", "up@example.com")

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

    # A stand-in executable for --interdiff (existence/x-bit are checked, the
    # interdiff binary itself is stubbed below).
    fake_interdiff = tmp_path / "fake-interdiff"
    fake_interdiff.write_text("#!/bin/sh\n")
    fake_interdiff.chmod(0o755)

    # The checkout's kt package and sibling modules must win over installed copies.
    sys.path.insert(0, str(Path(SCRIPT_PATH).resolve().parent))
    if "run_interdiff" in sys.modules:
        del sys.modules["run_interdiff"]
    spec = importlib.util.spec_from_file_location("run_interdiff", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    yield mod, repo_dir, upstream_sha, add_pr_commit, fake_interdiff

    if "run_interdiff" in sys.modules:
        del sys.modules["run_interdiff"]


def _run(mod, monkeypatch, repo_dir, fake_interdiff):
    argv = [
        "run_interdiff.py",
        "--repo",
        str(repo_dir),
        "--pr_branch",
        "pr",
        "--base_branch",
        "base",
        "--interdiff",
        str(fake_interdiff),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    mod.main()


class UnresolvableRemotes:
    """UpstreamRemotes stand-in whose commit-source labels never resolve."""

    @classmethod
    def from_yaml(cls):
        return cls()

    def fetch_for_commit_source(self, commit_source, sha, repo_dir):
        raise RuntimeError(f"Cannot resolve commit source '{commit_source}'")


def test_unresolvable_source_falls_back_to_mainline(interdiff_env, monkeypatch, capsys):
    """A commit-source label that cannot be fetched (e.g. linux-5.15.y-queue)
    must fall back to the mainline counterpart from the 'commit' tag instead
    of erroring the commit out of the report — the pre-CommitHeader script
    compared against mainline in this case."""
    mod, repo_dir, upstream_sha, add_pr_commit, fake_interdiff = interdiff_env
    add_pr_commit(
        f"backport: fix something\n\njira LE-1\ncommit {upstream_sha}\n"
        "commit-source linux-5.15.y-queue\ncommit-source-sha 5db6ef9847717329f12c5ea8aba7e9f588a980c0\n\nbody\n"
    )
    monkeypatch.setattr(mod, "UpstreamRemotes", UnresolvableRemotes)

    calls = {}

    def fake_run_interdiff(repo, backport_sha, upstream_hash, interdiff_path):
        calls["upstream"] = upstream_hash
        return True, ""

    monkeypatch.setattr(mod, "run_interdiff", fake_run_interdiff)

    _run(mod, monkeypatch, repo_dir, fake_interdiff)

    captured = capsys.readouterr()
    assert calls["upstream"] == upstream_sha  # interdiff ran against mainline
    assert "[WARN]" in captured.err
    assert "falling back to mainline" in captured.err
    assert "Error getting commit info" not in captured.out  # not an ❌ entry
    assert "All backported commits match their upstream counterparts." in captured.out


def test_unresolvable_source_without_mainline_still_errors(interdiff_env, monkeypatch, capsys):
    """No 'commit' tag to fall back to: the error must still be reported."""
    mod, repo_dir, upstream_sha, add_pr_commit, fake_interdiff = interdiff_env
    add_pr_commit(
        "backport: fix something\n\njira LE-1\ncommit -\n"
        "commit-source linux-5.15.y-queue\ncommit-source-sha 5db6ef9847717329f12c5ea8aba7e9f588a980c0\n\nbody\n"
    )
    monkeypatch.setattr(mod, "UpstreamRemotes", UnresolvableRemotes)
    monkeypatch.setattr(mod, "run_interdiff", lambda *a: (True, ""))

    _run(mod, monkeypatch, repo_dir, fake_interdiff)

    captured = capsys.readouterr()
    assert "[ERROR]" in captured.out
    assert "Error getting commit info" in captured.out
