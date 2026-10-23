"""Tests for kt.ktlib.ciq_tag header-block parsing.

The header block is the run of CIQ tag lines at the beginning of a commit
body.  These tests focus on the gap-continuation rule: unrecognized but
tag-shaped lines ('bugfix geneve_fixes', 'RFE: FUSE_IO_URING', 'ommit <sha>')
between recognized tags are part of the block, so the recognized tags after
them - above all the 'commit <sha>' anchor - are not silently dropped.
The examples are real commit-message shapes from the kernel-src-tree corpus
(761b8ec223d, 98830cc0771, cdcb67ef857, 8fa8c8c7e01, cb4b058f3b6).
"""

from kt.ktlib.ciq_tag import CiqMsg, CiqTag

GENEVE_FIXES_SHA = "791b4089e326271424b78f2fae778b20e53d071b"
FUSE_SHA = "9acb102522b92f24fba6b238b3668a4d9dfcb592"
OMMIT_TYPO_SHA = "7a60169d168d6aae70aca10b7b71070666068529"
GFS2_SHA = "dff1fb6d8b7abe5b1119fa060f5d6b3370bf10ac"


def make_msg(body: str, subject: str = "vxlan: use standard dst checks") -> str:
    return subject + "\n\n" + body


def tag_names(ciq_msg: CiqMsg) -> list:
    return [t._keyword for t in ciq_msg._tags]


# --- unrecognized tag lines between recognized tags ---


def test_recognized_tag_after_unknown_tag_line_is_kept():
    # 761b8ec223d shape: 'bugfix geneve_fixes' used to end the header block,
    # dropping the 'commit <sha>' anchor.
    msg = make_msg(
        "jira LE-1733\n"
        f"bugfix geneve_fixes\n"
        f"commit {GENEVE_FIXES_SHA}\n"
        "\n"
        "geneve device initially used only final basic checks.\n"
    )

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira", "bugfix", "commit"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) == GENEVE_FIXES_SHA


def test_colon_keyword_unknown_tag_line_is_kept():
    # 98830cc0771 shape: 'RFE: FUSE_IO_URING' with the colon form.
    msg = make_msg(
        "jira SECO-478\n"
        "RFE: FUSE_IO_URING\n"
        "commit-author Amir Goldstein <amir73il@gmail.com>\n"
        f"commit {FUSE_SHA}\n"
        "upstream-diff |\n"
        "\tkselftest_harness.h include uses relative path\n"
        "\n"
        "A FUSE mount that does not negotiate FUSE_IO_URING.\n"
    )

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira", "RFE", "commit-author", "commit", "upstream-diff"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) == FUSE_SHA


def test_multiple_unknown_lines_and_typo_keyword():
    # cdcb67ef857 shape: a typo'd 'ommit <sha>' keyword is a single-token
    # unrecognized line and continues the block, so the recognized
    # commit-source tag after it survives.
    msg = make_msg(
        "jira LE-2629\n"
        f"ommit {OMMIT_TYPO_SHA}\n"
        "commit-source https://gitlab.com/cki-project/kernel-ark/\n"
        "\n"
        "body prose\n"
    )

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira", "ommit", "commit-source"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT_SOURCE) == "https://gitlab.com/cki-project/kernel-ark/"


def test_lowercase_unknown_keyword():
    msg = make_msg("jira LE-2629\nfeature tools_hv\ncommit 78c8af872660c31779951583b6f1ebf283d95985\n\nbody\n")

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira", "feature", "commit"]


# --- round-trip fidelity ---


def test_get_message_roundtrips_byte_for_byte_with_unknown_tags():
    msg = make_msg(
        "jira LE-1733\n"
        f"bugfix geneve_fixes\n"
        f"commit {GENEVE_FIXES_SHA}\n"
        "\n"
        "geneve device initially used only final basic checks.\n"
        "\ttab-indented trailer\n"
    )

    assert CiqMsg(msg).get_message() == msg


def test_get_message_roundtrips_colon_and_indent_separators():
    msg = make_msg(f"jira SECO-478\nRFE: FUSE_IO_URING\nRFE:\tTAB_SEPARATED\ncommit {FUSE_SHA}\n\nprose body\n")

    assert CiqMsg(msg).get_message() == msg


# --- gaps that must NOT continue the block ---


def test_multiline_value_gap_is_prose_not_merged():
    # 8fa8c8c7e01 shape: 'feature Additional SecureBoot patches ...' carries a
    # multi-word value.  A multi-word rest-of-line is indistinguishable from
    # prose (eg. cb4b058f3b6 'cyclic statfs syncing, so the numbers reported
    # by "df" could easily get') and must not continue the block.
    msg = make_msg(
        "jira LE-2629\n"
        "feature Additional SecureBoot patches for dynamic lockdown\n"
        "commit 78c8af872660c31779951583b6f1ebf283d95985\n"
        "\n"
        "body\n"
    )

    ciq_msg = CiqMsg(msg)

    # Deliberate tradeoff: the block ends at the multi-word line, same as the
    # historical parser.
    assert tag_names(ciq_msg) == ["jira"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) is None


def test_prose_gap_between_tags_is_not_merged():
    msg = make_msg(f"jira KERNEL-1773\ncyclic statfs syncing broke things badly here\ncommit {GFS2_SHA}\n\nbody\n")

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) is None


def test_blank_line_gap_still_ends_block():
    msg = make_msg(f"jira KERNEL-1773\n\ncommit {GFS2_SHA}\n\nbody\n")

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira"]
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) is None


def test_indented_line_gap_ends_block():
    # Indented continuation lines (7079637d4fa 'commit-info' style) are prose
    # shape; the block must end before them.
    msg = make_msg(
        "jira LE-2629\n"
        "commit-info Checkout the commit sha above\n"
        "            listed above to find Debian patches\n"
        "\n"
        "body\n"
    )

    ciq_msg = CiqMsg(msg)

    assert tag_names(ciq_msg) == ["jira"]


# --- block placement rules ---


def test_block_must_start_with_recognized_tag():
    # 081056dc shape: body starting with non-tag lines has no header block,
    # even when recognized tags appear later in the prose.
    msg = make_msg(f"Some prose intro line\ncommit {GFS2_SHA}\n\nbody\n")

    ciq_msg = CiqMsg(msg)

    assert ciq_msg._tags == []
    assert ciq_msg.get_tag_value(CiqTag.COMMIT) is None


def test_tag_ordering_after_unknown_tags():
    # Recognized-tag default ordering still drives add_tag() insertion.
    msg = make_msg(f"jira KERNEL-1773\nfeature tools_hv\ncommit {GFS2_SHA}\n\nbody\n")

    ciq_msg = CiqMsg(msg)
    added = ciq_msg.add_tag(CiqTag.CVE, "CVE-2026-1234")

    assert added
    assert tag_names(ciq_msg) == ["jira", "cve", "feature", "commit"]
