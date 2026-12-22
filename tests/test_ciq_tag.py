"""Tests for ciq_tag.py on headers written by ciq-cherry-pick for alternate
commit sources."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ciq_tag import CiqMsg, CiqTag  # noqa: E402

MAINLINE_SHA = "a" * 40
SOURCE_SHA = "b" * 40

MSG = f"""subsys: fix something

jira VULN-1
cve CVE-2026-1234
commit-author Some One <someone@example.com>
commit-source linux-6.12.y
commit-source-sha {SOURCE_SHA}
commit {MAINLINE_SHA}

body
"""


def test_source_tags_are_part_of_the_tag_block():
    """An unknown keyword ends the tag block, hiding every tag after it."""
    msg = CiqMsg(MSG)

    assert msg.get_tag_value(CiqTag.COMMIT_SOURCE) == "linux-6.12.y"
    assert msg.get_tag_value(CiqTag.COMMIT_SOURCE_SHA) == SOURCE_SHA
    assert msg.get_tag_value(CiqTag.COMMIT) == MAINLINE_SHA
    assert msg.get_message() == MSG


def test_set_commit_replaces_the_existing_line():
    msg = CiqMsg(MSG)
    new_sha = "c" * 40

    msg.set_tag(CiqTag.COMMIT, new_sha)

    assert msg.get_message() == MSG.replace(f"commit {MAINLINE_SHA}", f"commit {new_sha}")


def test_add_upstream_diff_goes_after_commit():
    msg = CiqMsg(MSG)

    msg.add_tag(CiqTag.UPSTREAM_DIFF, "context differs")

    assert f"commit {MAINLINE_SHA}\nupstream-diff context differs\n" in msg.get_message()
