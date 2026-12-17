"""Tests for check_kernel_commits.py — the kernel-src-tree PR checker entry point.

These exercise the checker end to end against a real temporary git repo,
with the external vulns repo mocked out, mirroring the kernel-src-tree
validate-kernel-commits workflow usage (--pr-branch/--base_branch/
--upstream-ref/--markdown/--check-cves).
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = str(Path(__file__).resolve().parent.parent / "check_kernel_commits.py")

SUCCESS_STDOUT = "All referenced commits exist upstream and have no Fixes: tags."


def _git(repo_dir, *args):
    subprocess.run(["git", "-C", str(repo_dir), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def ckc_env(tmp_path, monkeypatch):
    """A git repo with an 'kernel-mainline' branch holding one upstream commit,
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

    # Make sure the checkout's kt package (and sibling script modules) win
    # over any installed copy: an installed mainline `kt` would shadow the
    # code under test.
    sys.path.insert(0, str(Path(SCRIPT_PATH).resolve().parent))
    spec = importlib.util.spec_from_file_location("check_kernel_commits", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # The vulns repo is an external network resource; CVE matching is faked
    # per-test.
    monkeypatch.setattr(mod, "CIQ_setup_vulns_repo", lambda vulns_repo: None)

    yield mod, repo_dir, upstream_sha, add_pr_commit


def _run(mod, monkeypatch, repo_dir, *extra_args):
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
        *extra_args,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    mod.main()


# --- comma-joined CVE list must not report a false mismatch (review item 6) ---


def test_comma_cve_list_no_false_mismatch(ckc_env, monkeypatch, capsys):
    """'cve CVE-A, CVE-B' (from --ciq-tag accumulation) compared against the
    scalar field reported CVE-MISMATCH when upstream was associated with the
    second CVE; compare against every CVE the commit references."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira VULN-1\ncve CVE-2026-1111, CVE-2026-2222\ncommit {upstream_sha}\n\nbody\n"
    )

    monkeypatch.setattr(mod, "CIQ_find_matching_cve", lambda vulns_repo, kernel_repo, hash_: "CVE-2026-2222")
    _run(mod, monkeypatch, repo_dir, "--check-cves")

    captured = capsys.readouterr()
    assert "CVE-MISMATCH" not in captured.out
    assert SUCCESS_STDOUT in captured.out


def test_repeated_cve_lines_no_false_mismatch(ckc_env, monkeypatch, capsys):
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(
        f"backport: fix something\n\njira VULN-1\ncve CVE-2026-1111\ncve CVE-2026-2222\ncommit {upstream_sha}\n\nbody\n"
    )

    monkeypatch.setattr(mod, "CIQ_find_matching_cve", lambda vulns_repo, kernel_repo, hash_: "CVE-2026-2222")
    _run(mod, monkeypatch, repo_dir, "--check-cves")

    captured = capsys.readouterr()
    assert "CVE-MISMATCH" not in captured.out
    assert SUCCESS_STDOUT in captured.out


def test_cve_mismatch_still_reported(ckc_env, monkeypatch, capsys):
    """A genuinely wrong CVE reference must still be flagged after the
    collection change."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(f"backport: fix something\n\njira VULN-1\ncve CVE-2026-9999\ncommit {upstream_sha}\n\nbody\n")

    monkeypatch.setattr(mod, "CIQ_find_matching_cve", lambda vulns_repo, kernel_repo, hash_: "CVE-2026-2222")
    _run(mod, monkeypatch, repo_dir, "--check-cves")

    captured = capsys.readouterr()
    assert "CVE-MISMATCH" in captured.out


def test_cve_bf_only_commits_are_not_cve_mismatches(ckc_env, monkeypatch, capsys):
    """Only the primary `cve` tag participates (mainline's checker never
    matched cve-bf/cve-pre): a cve-bf backport of a commit with an upstream
    CVE association must stay a CVE-MISSING warning, not become a mismatch."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(f"backport: fix something\n\njira VULN-1\ncve-bf CVE-2026-2222\ncommit {upstream_sha}\n\nbody\n")

    monkeypatch.setattr(mod, "CIQ_find_matching_cve", lambda vulns_repo, kernel_repo, hash_: "CVE-2026-2222")
    _run(mod, monkeypatch, repo_dir, "--check-cves")

    captured = capsys.readouterr()
    assert "CVE-MISMATCH" not in captured.out
    assert "CVE-MISSING" in captured.out


# --- note/warn diagnostics go to stderr (review item 2) ---


def test_untagged_commit_note_goes_to_stderr(ckc_env, monkeypatch, capsys):
    """The workflow pipes stdout through tee into the PR comment and treats
    every line besides the success message as a finding; the [NOTE] for
    untagged commits must stay on stderr or every PR with an untagged
    commit gets a spurious 'Upstream Linux Kernel Commit Check' comment."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit("untagged: some subject\n\njust a body, no commit tag\n")

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert captured.out.strip() == SUCCESS_STDOUT
    assert "[NOTE]" in captured.err
    assert "Mainline commit not present" in captured.err


# --- upstream sha extraction through the checker (review item 5) ---


def test_stable_style_commit_value_with_prose(ckc_env, monkeypatch, capsys):
    """'commit <sha> upstream.' (untagged stable-style commit body) must look
    up the sha, not the whole string, or every such PR got a NOTFOUND."""
    mod, repo_dir, upstream_sha, add_pr_commit = ckc_env
    add_pr_commit(f"backport: fix something\n\njira LE-1\ncommit {upstream_sha} upstream.\n\nbody\n")

    _run(mod, monkeypatch, repo_dir)

    captured = capsys.readouterr()
    assert "NOTFOUND" not in captured.out
    assert SUCCESS_STDOUT in captured.out
