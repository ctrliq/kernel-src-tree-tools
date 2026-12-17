"""Tests for ciq-cherry-pick.py

Imports the module via importlib (hyphenated filename, module-level
git.Repo(os.getcwd()) call) against temporary git repos. Test fixtures
use real commit data from ciqlts9_6 and rocky9_6 in ctrliq/kernel-src-tree.
"""

import importlib.util
import logging
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import git
import pytest

SCRIPT_PATH = str(Path(__file__).resolve().parent.parent / "ciq-cherry-pick.py")


@pytest.fixture
def cherry_pick_env(tmp_path, monkeypatch):
    """Create a git repo, chdir into it, and import ciq-cherry-pick.py.

    Returns (module, repo, tmp_path).
    """
    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as cw:
        cw.set_value("user", "name", "Backporter")
        cw.set_value("user", "email", "backporter@ciq.com")

    src = tmp_path / "net" / "sched"
    src.mkdir(parents=True)
    (src / "sch_qfq.c").write_text("// QFQ scheduler\nint qfq_init(void) { return 0; }\n")
    repo.index.add(["net/sched/sch_qfq.c"])
    repo.index.commit("Initial QFQ scheduler")

    monkeypatch.chdir(tmp_path)

    if "ciq_cherry_pick" in sys.modules:
        del sys.modules["ciq_cherry_pick"]
    spec = importlib.util.spec_from_file_location("ciq_cherry_pick", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    yield mod, repo, tmp_path

    if "ciq_cherry_pick" in sys.modules:
        del sys.modules["ciq_cherry_pick"]


def _create_upstream_commit(repo, tmp_path, msg, file_content, author_name, author_email):
    """Create a commit on a fresh branch from the current HEAD and return to the original branch."""
    original = repo.active_branch.name
    branch_name = f"upstream-{len(repo.heads)}"
    repo.create_head(branch_name).checkout()

    (tmp_path / "net" / "sched" / "sch_qfq.c").write_text(file_content)
    repo.index.add(["net/sched/sch_qfq.c"])
    commit = repo.index.commit(msg, author=git.Actor(author_name, author_email))

    repo.heads[original].checkout()
    return commit


# ---------------------------------------------------------------------------
# extract_cve_from_tag
# ---------------------------------------------------------------------------


class TestExtractCveFromTag:
    def test_cve_tag(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        assert mod.extract_cve_from_tag("cve CVE-2026-52976") == "CVE-2026-52976"

    def test_cve_bf_tag(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        assert mod.extract_cve_from_tag("cve-bf CVE-2025-38653") == "CVE-2025-38653"

    def test_cve_pre_not_matched(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        assert mod.extract_cve_from_tag("cve-pre CVE-2024-53216") is None

    def test_no_match(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        assert mod.extract_cve_from_tag("random text") is None

    def test_embedded_after_jira(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        assert mod.extract_cve_from_tag("jira VULN-123, cve CVE-2025-5678") == "CVE-2025-5678"


# ---------------------------------------------------------------------------
# manage_commit_message
# ---------------------------------------------------------------------------


class TestManageCommitMessage:
    """Modeled after ciqlts9_6 10d418025314 (drm/xe) and 0df72fa942dc (KVM)."""

    def _write_merge_msg(self, mod, lines):
        with open(mod.MERGE_MSG, "w") as f:
            f.writelines(lines)

    def _read_merge_msg(self, mod):
        with open(mod.MERGE_MSG) as f:
            return f.read()

    def test_standardizes_cve_commit(self, cherry_pick_env):
        """Verify full CIQ header: jira, cve, commit-author, commit."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(
                "drm/xe: Fix error cleanup in xe_exec_queue_create_ioctl()\n\n"
                "Two error handling issues exist.\n\n"
                'Fixes: 7970cb36966c ("drm/xe/hw_engine_group")\n'
                "Signed-off-by: Shuicheng Lin <shuicheng.lin@intel.com>\n"
            ),
            file_content="// fixed\nint qfq_init(void) { return 1; }\n",
            author_name="Shuicheng Lin",
            author_email="shuicheng.lin@intel.com",
        )
        sha = commit.hexsha

        self._write_merge_msg(
            mod,
            [
                "drm/xe: Fix error cleanup in xe_exec_queue_create_ioctl()\n",
                "\n",
                "Two error handling issues exist.\n",
                "\n",
                'Fixes: 7970cb36966c ("drm/xe/hw_engine_group")\n',
                "Signed-off-by: Shuicheng Lin <shuicheng.lin@intel.com>\n",
                f"(cherry picked from commit {sha})\n",
                "Signed-off-by: Backporter <backporter@ciq.com>\n",
            ],
        )

        mod.manage_commit_message(
            full_sha=sha,
            ciq_tags=["cve CVE-2026-52976"],
            jira_ticket="VULN-189406",
            commit_successful=True,
        )

        result = self._read_merge_msg(mod)
        assert "jira VULN-189406\n" in result
        assert "cve CVE-2026-52976\n" in result
        assert "commit-author Shuicheng Lin <shuicheng.lin@intel.com>\n" in result
        assert f"commit {sha}\n" in result
        assert "upstream-diff" not in result

    def test_conflict_adds_upstream_diff(self, cherry_pick_env):
        """commit_successful=False should insert upstream-diff marker."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="KVM: x86: Check for invalid root\n\nCheck for stale fault.\n\n"
            "Signed-off-by: Sean Christopherson <seanjc@google.com>\n",
            file_content="// kvm fix\n",
            author_name="Sean Christopherson",
            author_email="seanjc@google.com",
        )
        sha = commit.hexsha

        self._write_merge_msg(
            mod,
            [
                "KVM: x86: Check for invalid root\n",
                "\n",
                "Check for stale fault.\n",
                "\n",
                "Signed-off-by: Sean Christopherson <seanjc@google.com>\n",
                f"(cherry picked from commit {sha})\n",
                "Signed-off-by: Backporter <backporter@ciq.com>\n",
            ],
        )

        mod.manage_commit_message(
            full_sha=sha,
            ciq_tags=["cve CVE-2026-64561"],
            jira_ticket="VULN-195551",
            commit_successful=False,
        )

        result = self._read_merge_msg(mod)
        assert "upstream-diff |\n" in result
        assert "jira VULN-195551\n" in result

    def test_header_ordering(self, cherry_pick_env):
        """jira → cve → commit-author → commit, matching ciqlts9_6 format."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="nfsd: fix UAF\n\nFix UAF.\n\nSigned-off-by: Yang Erkun <yangerkun@huawei.com>\n",
            file_content="// nfsd fix\n",
            author_name="Yang Erkun",
            author_email="yangerkun@huawei.com",
        )
        sha = commit.hexsha

        self._write_merge_msg(
            mod,
            [
                "nfsd: fix UAF\n",
                "\n",
                "Fix UAF.\n",
                "\n",
                "Signed-off-by: Yang Erkun <yangerkun@huawei.com>\n",
                f"(cherry picked from commit {sha})\n",
                "Signed-off-by: Backporter <backporter@ciq.com>\n",
            ],
        )

        mod.manage_commit_message(
            full_sha=sha,
            ciq_tags=["cve CVE-2024-53216"],
            jira_ticket="VULN-167075",
            commit_successful=True,
        )

        result = self._read_merge_msg(mod)
        jira_pos = result.index("jira VULN-167075")
        cve_pos = result.index("cve CVE-2024-53216")
        author_pos = result.index("commit-author Yang Erkun")
        commit_pos = result.index(f"commit {sha}")
        assert jira_pos < cve_pos < author_pos < commit_pos

    def test_backup_created(self, cherry_pick_env):
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="fix something\n\nSigned-off-by: A <a@b.com>\n",
            file_content="// v2\n",
            author_name="A",
            author_email="a@b.com",
        )

        self._write_merge_msg(
            mod,
            [
                "fix something\n",
                "\n",
                "Signed-off-by: A <a@b.com>\n",
                f"(cherry picked from commit {commit.hexsha})\n",
                "Signed-off-by: Backporter <backporter@ciq.com>\n",
            ],
        )

        mod.manage_commit_message(commit.hexsha, [], None, True)
        assert os.path.exists(mod.MERGE_MSG_BAK)

    def test_multiple_jira_tickets(self, cherry_pick_env):
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="fix two things\n\nSigned-off-by: A <a@b.com>\n",
            file_content="// multi\n",
            author_name="A",
            author_email="a@b.com",
        )

        self._write_merge_msg(
            mod,
            [
                "fix two things\n",
                "\n",
                "Signed-off-by: A <a@b.com>\n",
                f"(cherry picked from commit {commit.hexsha})\n",
                "Signed-off-by: Backporter <backporter@ciq.com>\n",
            ],
        )

        mod.manage_commit_message(commit.hexsha, [], "VULN-100,VULN-200", True)

        result = self._read_merge_msg(mod)
        assert "jira VULN-100\n" in result
        assert "jira VULN-200\n" in result


# ---------------------------------------------------------------------------
# cherry_pick — full integration
# ---------------------------------------------------------------------------


class TestCherryPick:
    """Integration tests using real git cherry-pick operations.

    Modeled after ciqlts9_6 0df72fa942dc (KVM) and 42796dd9cd76 (net/sched).
    """

    def test_successful_cherry_pick(self, cherry_pick_env):
        """Clean cherry-pick produces CIQ-standardized commit on current branch."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(
                "KVM: x86: Check for invalid root after making MMU pages available\n\n"
                "Check for a stale page fault.\n\n"
                "Signed-off-by: Sean Christopherson <seanjc@google.com>\n"
                "Signed-off-by: Paolo Bonzini <pbonzini@redhat.com>\n"
            ),
            file_content=("// QFQ scheduler\nint qfq_init(void) { return 0; }\n// KVM fix applied\n"),
            author_name="Sean Christopherson",
            author_email="seanjc@google.com",
        )

        mod.cherry_pick(
            sha=commit.hexsha,
            ciq_tags=["cve CVE-2026-64561"],
            jira_ticket="VULN-195551",
            ignore_fixes_check=True,
        )

        msg = repo.head.commit.message
        assert "jira VULN-195551" in msg
        assert "cve CVE-2026-64561" in msg
        assert "commit-author Sean Christopherson <seanjc@google.com>" in msg
        assert f"commit {commit.hexsha}" in msg
        assert f"(cherry picked from commit {commit.hexsha})" in msg

    def test_cherry_pick_with_cve_bf(self, cherry_pick_env):
        """Cherry-pick with cve-bf tag, modeled after ciqlts9_6 64a032d7cc69."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(
                "proc: fix type confusion in pde_set_flags()\n\n"
                "Add !S_ISDIR test before calling pde_set_flags().\n\n"
                "Signed-off-by: wangzijie <wangzijie1@honor.com>\n"
            ),
            file_content="// proc fix\nint qfq_init(void) { return 0; }\n",
            author_name="wangzijie",
            author_email="wangzijie1@honor.com",
        )

        mod.cherry_pick(
            sha=commit.hexsha,
            ciq_tags=["cve-bf CVE-2025-38653"],
            jira_ticket="VULN-163195",
            ignore_fixes_check=True,
        )

        msg = repo.head.commit.message
        assert "cve-bf CVE-2025-38653" in msg
        assert "jira VULN-163195" in msg
        assert "commit-author wangzijie <wangzijie1@honor.com>" in msg

    def test_cherry_pick_conflict_raises(self, cherry_pick_env):
        """Conflicting cherry-pick raises CherryPickException, MERGE_MSG has CIQ header."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(
                "net/sched: act_api: use RCU with deferred freeing\n\n"
                "Fix race condition.\n\n"
                "Signed-off-by: Jamal Hadi Salim <jhs@mojatatu.com>\n"
            ),
            file_content="// upstream RCU version\nint qfq_init(void) { return 42; }\n",
            author_name="Jamal Hadi Salim",
            author_email="jhs@mojatatu.com",
        )

        # Make a conflicting change on the current branch
        (tmp_path / "net" / "sched" / "sch_qfq.c").write_text(
            "// main branch version\nint qfq_init(void) { return -1; }\n"
        )
        repo.index.add(["net/sched/sch_qfq.c"])
        repo.index.commit("Conflicting change on main")

        with pytest.raises(mod.CherryPickException):
            mod.cherry_pick(
                sha=commit.hexsha,
                ciq_tags=["cve CVE-2026-53264"],
                jira_ticket="VULN-189813",
                ignore_fixes_check=True,
            )

        with open(mod.MERGE_MSG) as f:
            merge_msg = f.read()

        assert "jira VULN-189813" in merge_msg
        assert "cve CVE-2026-53264" in merge_msg
        assert "upstream-diff |" in merge_msg

    def test_cherry_pick_no_tags(self, cherry_pick_env):
        """Cherry-pick without CIQ tags (non-CVE backport)."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(
                "SUNRPC: introduce cache_check_rcu\n\n"
                "Prepare patch for rcu context check.\n\n"
                "Signed-off-by: Yang Erkun <yangerkun@huawei.com>\n"
            ),
            file_content="// sunrpc\nint qfq_init(void) { return 0; }\n",
            author_name="Yang Erkun",
            author_email="yangerkun@huawei.com",
        )

        mod.cherry_pick(
            sha=commit.hexsha,
            ciq_tags=[],
            jira_ticket=None,
            ignore_fixes_check=True,
        )

        msg = repo.head.commit.message
        assert f"commit {commit.hexsha}" in msg
        assert "jira" not in msg
        assert "cve" not in msg


# ---------------------------------------------------------------------------
# check_fixes
# ---------------------------------------------------------------------------


class TestCheckFixes:
    def test_no_fixes_reference_warns(self, cherry_pick_env, caplog):
        """Commit without Fixes: reference logs a warning."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="Simple feature\n\nAdd feature.\n\nSigned-off-by: Dev <d@e.com>\n",
            file_content="// feature\n",
            author_name="Dev",
            author_email="d@e.com",
        )

        with caplog.at_level(logging.WARNING):
            mod.check_fixes(sha=commit.hexsha, ignore_fixes_check=False)

        assert "no fixes" in caplog.text.lower()

    def test_fixes_present_in_branch_passes(self, cherry_pick_env):
        """Fixes: pointing to initial commit (on current branch) should not raise."""
        mod, repo, tmp_path = cherry_pick_env

        init_sha = repo.head.commit.hexsha
        short_sha = init_sha[:12]

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg=(f'Fix a regression\n\nFixes: {short_sha} ("Initial QFQ scheduler")\nSigned-off-by: Dev <d@e.com>\n'),
            file_content="// regression fix\n",
            author_name="Dev",
            author_email="d@e.com",
        )

        # Should not raise — the referenced commit is on the current branch
        mod.check_fixes(sha=commit.hexsha, ignore_fixes_check=False)

    def test_fixes_missing_from_branch_raises(self, cherry_pick_env):
        """Fixes: pointing to upstream-only commit should raise RuntimeError."""
        mod, repo, tmp_path = cherry_pick_env
        original = repo.active_branch.name

        # Create first upstream commit (the one that will be referenced by Fixes:)
        repo.create_head("upstream-base").checkout()
        (tmp_path / "net" / "sched" / "sch_qfq.c").write_text("// upstream base change\n")
        repo.index.add(["net/sched/sch_qfq.c"])
        base_commit = repo.index.commit(
            "upstream: introduce feature\n\nNew feature.\n\nSigned-off-by: A <a@b.com>\n",
            author=git.Actor("A", "a@b.com"),
        )
        base_short = base_commit.hexsha[:12]

        # Create second upstream commit that fixes the first
        (tmp_path / "net" / "sched" / "sch_qfq.c").write_text("// upstream fix for base\n")
        repo.index.add(["net/sched/sch_qfq.c"])
        fix_commit = repo.index.commit(
            f"upstream: fix regression from feature\n\n"
            f'Fixes: {base_short} ("upstream: introduce feature")\n'
            f"Signed-off-by: B <b@c.com>\n",
            author=git.Actor("B", "b@c.com"),
        )

        repo.heads[original].checkout()

        with pytest.raises(RuntimeError, match="not part of the tree"):
            mod.check_fixes(sha=fix_commit.hexsha, ignore_fixes_check=False)

    def test_fixes_missing_ignored_when_flag_set(self, cherry_pick_env, caplog):
        """With ignore_fixes_check=True, missing Fixes: ref warns instead of raising."""
        mod, repo, tmp_path = cherry_pick_env
        original = repo.active_branch.name

        repo.create_head("upstream-ign").checkout()
        (tmp_path / "net" / "sched" / "sch_qfq.c").write_text("// base\n")
        repo.index.add(["net/sched/sch_qfq.c"])
        base = repo.index.commit("base\n\nSigned-off-by: A <a@b.com>\n", author=git.Actor("A", "a@b.com"))

        (tmp_path / "net" / "sched" / "sch_qfq.c").write_text("// fix\n")
        repo.index.add(["net/sched/sch_qfq.c"])
        fix = repo.index.commit(
            f'fix\n\nFixes: {base.hexsha[:12]} ("base")\nSigned-off-by: B <b@c.com>\n',
            author=git.Actor("B", "b@c.com"),
        )

        repo.heads[original].checkout()

        with caplog.at_level(logging.WARNING):
            mod.check_fixes(sha=fix.hexsha, ignore_fixes_check=True)
        # Should not raise


# ---------------------------------------------------------------------------
# update_jira_success / update_jira_failure
# ---------------------------------------------------------------------------


class TestUpdateJira:
    def test_success_dry_run_prints(self, cherry_pick_env, capsys):
        mod, _, _ = cherry_pick_env
        mod.update_jira_success(
            jira_instance=MagicMock(),
            ticket_key="VULN-189406",
            jira_dry_run=True,
        )
        out = capsys.readouterr().out
        assert "DRY-RUN" in out
        assert "VULN-189406" in out

    def test_success_calls_jira_methods(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        jira = MagicMock()
        mod.update_jira_success(jira_instance=jira, ticket_key="VULN-189406", jira_dry_run=False)

        jira.assign_ticket.assert_called_once_with(issue_key="VULN-189406")
        jira.transition_issue.assert_called_once_with(
            issue_key="VULN-189406",
            transition_name="In Progress",
        )
        jira.update_labels.assert_called_once_with(
            issue_key="VULN-189406",
            labels=["automated-patch-applied"],
        )
        jira.add_worklog.assert_called_once()

    def test_success_none_ticket_is_noop(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        jira = MagicMock()
        mod.update_jira_success(jira_instance=jira, ticket_key=None, jira_dry_run=False)
        jira.assign_ticket.assert_not_called()

    def test_success_none_jira_is_noop(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        mod.update_jira_success(jira_instance=None, ticket_key="VULN-189406", jira_dry_run=False)
        # Should not raise

    def test_failure_dry_run_prints(self, cherry_pick_env, capsys):
        mod, _, _ = cherry_pick_env
        mod.update_jira_failure(
            jira_instance=MagicMock(),
            ticket_key="VULN-189406",
            jira_dry_run=True,
        )
        out = capsys.readouterr().out
        assert "DRY-RUN" in out
        assert "automated-patch-failed" in out

    def test_failure_calls_update_labels(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        jira = MagicMock()
        mod.update_jira_failure(jira_instance=jira, ticket_key="VULN-189406", jira_dry_run=False)
        jira.update_labels.assert_called_once_with(
            issue_key="VULN-189406",
            labels=["automated-patch-failed"],
        )

    def test_failure_none_ticket_is_noop(self, cherry_pick_env):
        mod, _, _ = cherry_pick_env
        jira = MagicMock()
        mod.update_jira_failure(jira_instance=jira, ticket_key=None, jira_dry_run=False)
        jira.update_labels.assert_not_called()


# ---------------------------------------------------------------------------
# Alternate commit sources (--commit-source / --commit-source-sha)
# ---------------------------------------------------------------------------


def _write_source_merge_msg(mod):
    with open(mod.MERGE_MSG, "w") as f:
        f.writelines(
            [
                "auth: reject invalid authsize\n",
                "\n",
                "Body text.\n",
                "\n",
                "\tSigned-off-by: Yucheng Lu <kanolyc@gmail.com>\n",
            ]
        )


class TestManageCommitMessageSource:
    def test_source_pick_records_provenance_and_dash_commit(self, cherry_pick_env):
        """A source-only pick records 'commit -' (no mainline counterpart)
        plus the commit-source/commit-source-sha provenance tags, and must
        NOT record the picked source sha on the 'commit' line: that line is
        the mainline anchor the PR checkers validate against."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="auth: reject invalid authsize\n",
            file_content="// fixed\nint qfq_init(void) { return 1; }\n",
            author_name="Yucheng Lu",
            author_email="kanolyc@gmail.com",
        )
        _write_source_merge_msg(mod)

        mod.manage_commit_message(
            full_sha=commit.hexsha,
            ciq_tags=["cve-bf CVE-2026-31431"],
            jira_ticket="VULN-181881",
            commit_successful=True,
            commit_source_tags=["commit-source centos-stream-9", f"commit-source-sha {commit.hexsha}"],
            commit_value="-",
        )

        result = self._read(mod)
        assert "commit -\n" in result
        assert "commit-source centos-stream-9\n" in result
        assert f"commit-source-sha {commit.hexsha}\n" in result
        assert "commit-author Yucheng Lu <kanolyc@gmail.com>\n" in result
        # the source sha is provenance, not the mainline anchor
        assert f"commit {commit.hexsha}\n" not in result

    def test_source_pick_with_mainline_counterpart(self, cherry_pick_env):
        """When the mainline counterpart is known it stays on the 'commit'
        line and the picked source sha only appears as commit-source-sha."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="stable: fix something\n",
            file_content="// fixed\nint qfq_init(void) { return 1; }\n",
            author_name="Stable Author",
            author_email="stable@example.com",
        )
        _write_source_merge_msg(mod)
        mainline_sha = "a" * 40

        mod.manage_commit_message(
            full_sha=commit.hexsha,
            ciq_tags=[],
            jira_ticket="VULN-1",
            commit_successful=True,
            commit_source_tags=["commit-source linux-6.12.y", f"commit-source-sha {commit.hexsha}"],
            commit_value=mainline_sha,
        )

        result = self._read(mod)
        assert f"commit {mainline_sha}\n" in result
        assert f"commit-source-sha {commit.hexsha}\n" in result
        assert f"commit {commit.hexsha}\n" not in result

    def test_default_commit_value_is_pick_sha(self, cherry_pick_env):
        """Without source parameters the behavior is unchanged: the picked
        sha is the 'commit' line (mainline pick)."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="plain: fix\n",
            file_content="// fixed\n",
            author_name="Author",
            author_email="author@example.com",
        )
        _write_source_merge_msg(mod)

        mod.manage_commit_message(full_sha=commit.hexsha, ciq_tags=[], jira_ticket=None, commit_successful=True)

        result = self._read(mod)
        assert f"commit {commit.hexsha}\n" in result
        assert "commit-source" not in result

    @staticmethod
    def _read(mod):
        with open(mod.MERGE_MSG) as f:
            return f.read()


class TestCherryPickSource:
    def test_source_pick_end_to_end(self, cherry_pick_env):
        """cherry_pick() with source parameters produces a commit carrying
        the provenance header and the picked content."""
        mod, repo, tmp_path = cherry_pick_env

        commit = _create_upstream_commit(
            repo,
            tmp_path,
            msg="net: fix the thing\n\nBody.\n\nSigned-off-by: Src Author <src@example.com>\n",
            file_content="// QFQ scheduler\nint qfq_init(void) { return 2; }\n",
            author_name="Src Author",
            author_email="src@example.com",
        )

        mod.cherry_pick(
            sha=commit.hexsha,
            ciq_tags=["cve-bf CVE-2026-31431"],
            jira_ticket="VULN-181881",
            ignore_fixes_check=True,
            commit_source_tags=["commit-source centos-stream-9", f"commit-source-sha {commit.hexsha}"],
            commit_value="-",
        )

        msg = repo.head.commit.message
        assert "jira VULN-181881" in msg
        assert "cve-bf CVE-2026-31431" in msg
        assert "commit-author Src Author <src@example.com>" in msg
        assert "commit -" in msg
        assert "commit-source centos-stream-9" in msg
        assert f"commit-source-sha {commit.hexsha}" in msg


class TestFullCherryPickSource:
    def _make_cmd(self, mod):
        """full_cherry_pick with cherry_pick/fixes/jira isolated by mocks."""
        from unittest.mock import MagicMock

        cmd = mod
        cmd.cherry_pick = MagicMock()
        cmd.cherry_pick_fixes = MagicMock()
        cmd.update_jira_success = MagicMock()
        cmd.update_jira_failure = MagicMock()
        return cmd

    def test_source_only_pick_skips_fixes(self, cherry_pick_env):
        """No mainline counterpart ('-') means there is nothing to look for
        Fixes: references in mainline; jira success still fires."""
        mod, repo, tmp_path = cherry_pick_env
        self._make_cmd(mod)

        source_sha = "5" * 40
        mod.full_cherry_pick(
            sha=source_sha,
            ciq_tags=[],
            jira_ticket="VULN-1",
            upstream_ref="origin/kernel-mainline",
            ignore_fixes_check=True,
            jira_instance=None,
            vulns_repo="../vulns",
            jira_dry_run=False,
            commit_source_tags=["commit-source centos-stream-9", f"commit-source-sha {source_sha}"],
            mainline_commit="-",
        )

        mod.cherry_pick.assert_called_once()
        assert mod.cherry_pick.call_args.kwargs["commit_value"] == "-"
        mod.cherry_pick_fixes.assert_not_called()
        mod.update_jira_success.assert_called_once()

    def test_source_pick_with_mainline_uses_counterpart_for_fixes(self, cherry_pick_env):
        """With a known mainline counterpart, follow-up Fixes: picking runs
        against that mainline sha, not the source sha."""
        mod, repo, tmp_path = cherry_pick_env
        self._make_cmd(mod)

        source_sha = "5" * 40
        mainline_sha = "a" * 40
        mod.full_cherry_pick(
            sha=source_sha,
            ciq_tags=[],
            jira_ticket="VULN-1",
            upstream_ref="origin/kernel-mainline",
            ignore_fixes_check=True,
            jira_instance=None,
            vulns_repo="../vulns",
            jira_dry_run=False,
            commit_source_tags=["commit-source linux-6.12.y", f"commit-source-sha {source_sha}"],
            mainline_commit=mainline_sha,
        )

        mod.cherry_pick_fixes.assert_called_once()
        assert mod.cherry_pick_fixes.call_args.kwargs["sha"] == mainline_sha
        mod.update_jira_success.assert_called_once()

    @pytest.mark.parametrize("mainline_commit, expected", [("a" * 40, "a" * 40), ("-", "5" * 40), (None, "5" * 40)])
    def test_cve_lookup_prefers_mainline_counterpart(self, cherry_pick_env, mainline_commit, expected):
        """cve_search only knows mainline shas: a source pick with a known
        counterpart is looked up by it, anything else by the picked sha. The
        source sha is still what gets picked."""
        mod, repo, tmp_path = cherry_pick_env
        self._make_cmd(mod)
        mod.CIQ_find_matching_cve = MagicMock(return_value="CVE-2026-0002")

        source_sha = "5" * 40
        mod.full_cherry_pick(
            sha=source_sha,
            ciq_tags=["cve CVE-2026-0001"],
            jira_ticket="VULN-1",
            upstream_ref="origin/kernel-mainline",
            ignore_fixes_check=True,
            jira_instance=None,
            vulns_repo="../vulns",
            jira_dry_run=False,
            commit_source_tags=[f"commit-source-sha {source_sha}"] if mainline_commit else None,
            mainline_commit=mainline_commit,
        )

        assert mod.CIQ_find_matching_cve.call_args.kwargs["hash_"] == expected
        assert mod.cherry_pick.call_args.kwargs["sha"] == source_sha
        assert mod.cherry_pick.call_args.kwargs["ciq_tags"] == ["cve CVE-2026-0002"]

    def test_mainline_pick_unchanged(self, cherry_pick_env):
        """Without source parameters full_cherry_pick behaves exactly as
        before: fixes are looked up for the picked (mainline) sha."""
        mod, repo, tmp_path = cherry_pick_env
        self._make_cmd(mod)

        mainline_sha = "a" * 40
        mod.full_cherry_pick(
            sha=mainline_sha,
            ciq_tags=[],
            jira_ticket="VULN-1",
            upstream_ref="origin/kernel-mainline",
            ignore_fixes_check=True,
            jira_instance=None,
            vulns_repo="../vulns",
            jira_dry_run=False,
        )

        mod.cherry_pick_fixes.assert_called_once()
        assert mod.cherry_pick_fixes.call_args.kwargs["sha"] == mainline_sha


class TestResolveProvenanceSha:
    def test_local_sha_expanded(self, cherry_pick_env, capsys):
        mod, repo, tmp_path = cherry_pick_env
        commit = _create_upstream_commit(
            repo, tmp_path, msg="x\n", file_content="//\n", author_name="A", author_email="a@example.com"
        )

        assert mod._resolve_provenance_sha(commit.hexsha[:12]) == commit.hexsha

    def test_full_sha_kept_verbatim_when_not_local(self, cherry_pick_env):
        """The mainline counterpart of a source pick may not exist locally;
        a full 40-char sha is provenance and must be kept verbatim."""
        mod, _, _ = cherry_pick_env
        missing = "7" * 40

        assert mod._resolve_provenance_sha(missing) == missing

    def test_short_unresolvable_sha_errors(self, cherry_pick_env, capsys):
        mod, _, _ = cherry_pick_env

        with pytest.raises(SystemExit) as excinfo:
            mod._resolve_provenance_sha("0123456789ab")

        assert excinfo.value.code == 1
        assert "40-char" in capsys.readouterr().out
