"""Tests for kt.ktlib.commit_header.CommitHeader."""

import re

import pytest

from kt.ktlib.commit_header import CommitHeader

MAINLINE_SHA = "2abd5287f08319fa35764566b15c6e22cb1068db"
SOURCE_SHA = "5db6ef9847717329f12c5ea8aba7e9f588a980c0"

# Real-world shaped body (JIRA KERNEL-516 example): source-only commit,
# mainline sha not known yet (commit -).
SOURCE_COMMIT_BODY = """
jira VULN-181881
cve-bf CVE-2026-31431
commit-author Yucheng Lu <kanolyc@gmail.com>
commit -
commit-source-sha 5db6ef9847717329f12c5ea8aba7e9f588a980c0
commit-source centos-stream-9

authencesn requires either a zero authsize or an authsize of at least
4 bytes because the ESN encrypt/decrypt paths always move 4 bytes of
high-order sequence number data at the end of the authenticated data.

    Signed-off-by: Yucheng Lu <kanolyc@gmail.com>
    Signed-off-by: Herbert Xu <herbert@gondor.apana.org.au>

"""

MAINLINE_COMMIT_BODY = f"""
jira VULN-195551
cve CVE-2026-64561
commit-author Sean Christopherson <seanjc@google.com>
commit {MAINLINE_SHA}

KVM: x86: Check for invalid/obsolete root after making MMU pages available

    Signed-off-by: Sean Christopherson <seanjc@google.com>

"""


# --- parsing ---


def test_from_commit_body_source_only():
    header = CommitHeader.from_commit_body(commit_body=SOURCE_COMMIT_BODY)

    assert header.jira == "VULN-181881"
    assert header.cve_bf == "CVE-2026-31431"
    assert header.commit_author == "Yucheng Lu <kanolyc@gmail.com>"
    assert header.commit == "-"
    assert header.commit_source == "centos-stream-9"
    assert header.commit_source_sha == SOURCE_SHA


def test_from_commit_body_mainline():
    header = CommitHeader.from_commit_body(commit_body=MAINLINE_COMMIT_BODY)

    assert header.jira == "VULN-195551"
    assert header.cve == "CVE-2026-64561"
    assert header.commit == MAINLINE_SHA
    assert header.commit_source is None
    assert header.commit_source_sha is None


def test_from_commit_body_ignores_body_lines():
    """Tag parsing must stop at the tags block; body text is not misread as tags."""
    header = CommitHeader.from_commit_body(commit_body=MAINLINE_COMMIT_BODY)

    # 'commit ' appearing in prose must not overwrite the parsed sha
    assert header.commit == MAINLINE_SHA


# --- multiline tag running to the end of the message ---


def test_from_commit_body_multiline_tag_at_eof():
    """A multiline tag value running to the end of the message without a
    trailing blank line used to raise ValueError from TagPosition
    (boundary_start >= boundary_end), aborting the whole jira_pr_check /
    run_interdiff report over one commit."""
    header = CommitHeader.from_commit_body(
        commit_body="subject line\n\nupstream-diff | first line of explanation\n    continuation line\n"
    )

    assert header.upstream_diff == "| first line of explanation\n    continuation line"


def test_from_commit_body_multiline_tag_at_eof_with_trailing_blank_line():
    header = CommitHeader.from_commit_body(
        commit_body="subject line\n\nupstream-diff | first line of explanation\n    continuation line\n\n"
    )

    assert header.upstream_diff == "| first line of explanation\n    continuation line"


def test_from_commit_body_empty_commit_tag_at_eof():
    # Empty-Commit is a multiline tag too; it lands in extras (no dataclass field).
    header = CommitHeader.from_commit_body(commit_body="subject\n\nEmpty-Commit |\n")

    assert header.extras == {"Empty_Commit": "|"}


def test_from_commit_body_keeps_tags_after_custom_lines():
    """Unrecognized tag-shaped lines between recognized tags must not end the block.

    Real-world shape (kernel-src-tree 761b8ec223d): a 'bugfix geneve_fixes'
    line between 'jira' and 'commit' used to end the header block, so the
    'commit <sha>' anchor was dropped and check_kernel_commits.py /
    run_interdiff.py silently skipped the commit as having no mainline
    reference.
    """
    body = """
jira LE-1733
bugfix geneve_fixes
commit-author Ilya Maximov <i.maximov@samsung.ru>
commit 791b4089e326271424b78f2fae778b20e53d071b

vxlan: Drop geneve_features_check() call
"""
    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.jira == "LE-1733"
    assert header.commit == "791b4089e326271424b78f2fae778b20e53d071b"
    assert header.upstream_commits() == ["791b4089e326271424b78f2fae778b20e53d071b"]
    assert header.extras == {"bugfix": "geneve_fixes"}


# --- to_str round trip ---


def test_to_str_returns_tag_lines():
    header = CommitHeader(
        jira="VULN-181881",
        cve_bf="CVE-2026-31431",
        commit="-",
        commit_source="centos-stream-9",
        commit_source_sha=SOURCE_SHA,
    )

    result = header.to_str()

    assert result == (
        "jira VULN-181881\n"
        "cve-bf CVE-2026-31431\n"
        "commit -\n"
        "commit-source centos-stream-9\n"
        "commit-source-sha 5db6ef9847717329f12c5ea8aba7e9f588a980c0"
    )


def test_to_str_round_trip_source_only():
    """from_commit_body -> to_str -> from_commit_body must be stable."""
    header = CommitHeader.from_commit_body(commit_body=SOURCE_COMMIT_BODY)

    rebuilt = CommitHeader.from_commit_body(commit_body="\n" + header.to_str() + "\n\n" + "body text\n")

    assert rebuilt == header


def test_to_str_omits_empty_fields():
    header = CommitHeader(commit=MAINLINE_SHA)

    assert header.to_str() == f"commit {MAINLINE_SHA}"


def test_to_str_no_fields_set():
    assert CommitHeader().to_str() == ""


# --- from_dict filtering ---


def test_from_dict_routes_unknown_keys_to_extras():
    # Unknown keys are preserved in extras (F7/F11) instead of silently dropped.
    header = CommitHeader.from_dict({"jira": "VULN-1", "commit": MAINLINE_SHA, "not_a_field": "x"})

    assert header.jira == "VULN-1"
    assert header.commit == MAINLINE_SHA
    assert not hasattr(header, "not_a_field")
    assert header.extras == {"not_a_field": "x"}


# --- cve helpers ---


def test_is_cve_true_for_each_variant():
    assert CommitHeader(cve="CVE-1").is_cve()
    assert CommitHeader(cve_bf="CVE-1").is_cve()
    assert CommitHeader(cve_pre="CVE-1").is_cve()


def test_is_cve_false():
    assert not CommitHeader(commit=MAINLINE_SHA).is_cve()


def test_cve_number_prefers_cve():
    assert CommitHeader(cve="CVE-1", cve_bf="CVE-2").cve_number() == "CVE-1"


def test_cve_number_falls_back_to_bf_then_pre():
    assert CommitHeader(cve_bf="CVE-2").cve_number() == "CVE-2"
    assert CommitHeader(cve_pre="CVE-3").cve_number() == "CVE-3"
    assert CommitHeader().cve_number() is None


def test_set_cve_clears_other_cve_tags():
    header = CommitHeader(cve_bf="CVE-2", cve_pre="CVE-3")

    header.set_cve("CVE-9")

    assert header.cve == "CVE-9"
    assert header.cve_bf is None
    assert header.cve_pre is None


def test_make_it_cve_bf_swaps_cve():
    header = CommitHeader(cve="CVE-1")

    header.make_it_cve_bf()

    assert header.cve is None
    assert header.cve_bf == "CVE-1"


def test_make_it_cve_bf_keeps_existing_bf():
    header = CommitHeader(cve="CVE-1", cve_bf="CVE-2")

    header.make_it_cve_bf()

    # Already has a cve_bf value - leave it alone
    assert header.cve == "CVE-1"
    assert header.cve_bf == "CVE-2"


def test_make_it_cve_bf_noop_without_cve():
    header = CommitHeader(commit=MAINLINE_SHA)

    header.make_it_cve_bf()

    assert not header.is_cve()


def test_all_cves():
    assert CommitHeader(cve="CVE-1", cve_bf="CVE-2", cve_pre="CVE-3").all_cves() == ["CVE-1", "CVE-2", "CVE-3"]
    assert CommitHeader(commit=MAINLINE_SHA).all_cves() == []


def test_all_cves_splits_comma_separated_values():
    """'cve CVE-1, CVE-2' on one line yields individual CVE numbers, not one
    glued string that can never match a ticket."""
    assert CommitHeader(cve="CVE-1, CVE-2", cve_pre="CVE-3").all_cves() == ["CVE-1", "CVE-2", "CVE-3"]


def test_all_cves_collects_repeated_tag_lines():
    """Repeated cve lines must all be collected, not only the first value
    that the scalar fields hold (jira_pr_check.py compares every ticket CVE
    against them)."""
    body = "subject line\n\njira VULN-100\ncve CVE-2026-1234\ncve CVE-2026-5678\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    assert header.all_cves() == ["CVE-2026-1234", "CVE-2026-5678"]


def test_all_cves_repeated_lines_across_families():
    body = "subject line\n\ncve CVE-2026-1, cve-2026-2\ncve-bf CVE-2026-3\ncve-pre CVE-2026-4\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    assert header.all_cves() == ["CVE-2026-1", "CVE-2026-2", "CVE-2026-3", "CVE-2026-4"]


def test_set_cve_clears_raw_occurrences():
    """set_cve() must leave _raw_tags consistent, or all_cves()/to_str() keep
    reporting the tags that were just replaced."""
    body = "subject line\n\njira VULN-100\ncve CVE-2026-1\ncve-bf CVE-2026-2\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    header.set_cve("CVE-2026-9")

    assert header.all_cves() == ["CVE-2026-9"]
    assert header.to_str().splitlines() == ["jira VULN-100", "cve CVE-2026-9"]


def test_make_it_cve_bf_moves_raw_occurrences():
    body = "subject line\n\njira VULN-100\ncve CVE-2026-1\ncve CVE-2026-2\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    header.make_it_cve_bf()

    assert header.all_cves() == ["CVE-2026-1", "CVE-2026-2"]
    assert header.to_str().splitlines() == ["jira VULN-100", "cve-bf CVE-2026-1", "cve-bf CVE-2026-2"]


def test_assigning_field_after_parse_wins_over_raw():
    """Assigning a dataclass field on a parsed header is silently ignored
    today: _raw_tags takes precedence in to_str()/jiras()/all_cves() and keeps
    reporting the parsed values.  The assignment must drop the parsed
    occurrences of that field."""
    body = "subject line\n\njira VULN-100\njira VULN-200\ncommit " + MAINLINE_SHA + "\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    header.jira = "VULN-9"

    assert header.jiras() == ["VULN-9"]
    assert header.to_str().splitlines() == ["jira VULN-9", f"commit {MAINLINE_SHA}"]


def test_assigning_commit_after_parse_updates_upstream_commits():
    body = "subject line\n\njira VULN-100\ncommit " + MAINLINE_SHA + "\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    header.commit = SOURCE_SHA

    assert header.upstream_commits() == [SOURCE_SHA]


def test_to_str_emits_one_line_per_repeated_tag():
    body = "subject line\n\njira VULN-100\njira VULN-200\ncve CVE-2026-1\ncve CVE-2026-2\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    assert header.to_str().splitlines() == [
        "jira VULN-100",
        "jira VULN-200",
        "cve CVE-2026-1",
        "cve CVE-2026-2",
    ]

    # and re-parsing the output keeps every value
    reparsed = CommitHeader.from_commit_body("s\n\n" + header.to_str() + "\n\nbody\n")
    assert reparsed.jiras() == ["VULN-100", "VULN-200"]
    assert reparsed.all_cves() == ["CVE-2026-1", "CVE-2026-2"]


def test_to_str_splits_comma_joined_cve_values():
    """'--ciq-tag "cve CVE-A, cve CVE-B"' accumulates into one scalar value;
    the commit message must carry one cve line per CVE so
    check_kernel_commits.py compares the real CVE list (see primary_cves)."""
    header = CommitHeader(jira="VULN-1", cve="CVE-2026-1111, CVE-2026-2222", commit=MAINLINE_SHA)

    assert header.to_str().splitlines() == [
        "jira VULN-1",
        "cve CVE-2026-1111",
        "cve CVE-2026-2222",
        f"commit {MAINLINE_SHA}",
    ]


def test_to_str_writes_extras_before_upstream_diff():
    """upstream-diff is a multiline tag running to the next blank line; extras
    written after it were parsed back as part of its value and lost."""
    header = CommitHeader(commit=MAINLINE_SHA, upstream_diff="|", extras={"feature": "tools_hv"})

    text = header.to_str()
    assert text.splitlines() == [
        f"commit {MAINLINE_SHA}",
        "feature tools_hv",
        "upstream-diff |",
    ]

    reparsed = CommitHeader.from_commit_body(commit_body=f"subject\n\n{text}\n\nbody\n")
    assert reparsed.extras == {"feature": "tools_hv"}
    assert reparsed.upstream_diff == "|"


def test_jiras_splits_comma_separated_values():
    assert CommitHeader(jira="VULN-100, VULN-200").jiras() == ["VULN-100", "VULN-200"]
    assert CommitHeader(jira="VULN-100").jiras() == ["VULN-100"]
    assert CommitHeader().jiras() == []


def test_jiras_splits_whitespace_separated_values():
    """'jira VULN-1 VULN-2' on one line must yield two tickets; splitting on
    commas alone left 'VULN-1 VULN-2' as one bogus ticket that still passes
    the VULN- filter in jira_pr_check.py and reaches jira.issue()."""
    assert CommitHeader(jira="VULN-100 VULN-200").jiras() == ["VULN-100", "VULN-200"]
    # mixed separators
    assert CommitHeader(jira="VULN-100, VULN-200 VULN-300").jiras() == [
        "VULN-100",
        "VULN-200",
        "VULN-300",
    ]


def test_all_cves_splits_whitespace_separated_values():
    assert CommitHeader(cve="CVE-2026-1111 CVE-2026-2222").all_cves() == [
        "CVE-2026-1111",
        "CVE-2026-2222",
    ]
    assert CommitHeader(cve="CVE-2026-1111,CVE-2026-2222 cve-2026-3333").all_cves() == [
        "CVE-2026-1111",
        "CVE-2026-2222",
        "CVE-2026-3333",
    ]


def test_jiras_collects_repeated_lines():
    body = "subject line\n\njira VULN-100\njira VULN-200\ncve CVE-1\n\nbody\n"
    header = CommitHeader.from_commit_body(body)

    assert header.jiras() == ["VULN-100", "VULN-200"]
    assert header.jira == "VULN-100"


def test_from_dict_normalizes_lowercase_cve():
    """CVE matching used to be case-insensitive with .upper(); keep values
    normalized so 'cve cve-2026-1234' still compares equal to tickets."""
    assert CommitHeader.from_dict({"cve": "cve-2026-1234"}).cve == "CVE-2026-1234"
    assert CommitHeader.from_dict({"cve_bf": "CVE-2026-1"}).cve_bf == "CVE-2026-1"
    # Non-CVE-shaped values pass through untouched
    assert CommitHeader.from_dict({"cve": "CVE-2026-52976 with suffix"}).cve == "CVE-2026-52976 with suffix"


def test_from_commit_body_parses_lowercase_tag_keyword():
    body = "jira VULN-1\nCve cve-2026-1234\ncommit " + MAINLINE_SHA + "\n\nbody\n"

    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.cve == "CVE-2026-1234"


def test_from_dict_unknown_none_values_not_collected():
    """None-valued unknown keys (e.g. unset CLI fields) must not land in extras."""
    header = CommitHeader.from_dict({"jira": "VULN-1", "not_a_field": None})

    assert not header.extras


# --- upstream_commits: value normalization ---


def test_upstream_commits_takes_leading_sha_token():
    """'commit <sha> upstream.' is how untagged stable commits begin their
    body; the checker must look up the sha, not the whole string."""
    body = f"subject\n\njira LE-1\ncommit {MAINLINE_SHA} upstream.\n\nbody\n"

    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.commit == f"{MAINLINE_SHA} upstream."
    assert header.upstream_commits() == [MAINLINE_SHA]


def test_upstream_commits_ignores_capitalized_commit_prose():
    """An untagged commit whose body starts 'Commit <sha> ("subject")
    introduced ...' is upstream prose, not a CIQ commit tag: the keyword
    regex is case-insensitive (to tolerate 'Cve CVE-...'), but only a
    lowercase 'commit' keyword is a real tag - the pre-CommitHeader
    checkers matched '^commit' case-sensitively."""
    body = f'subject\n\nCommit {MAINLINE_SHA} ("x") introduced something\n\nbody\n'

    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.commit is None
    assert header.upstream_commits() == []


def test_upstream_commits_ignores_url_values():
    body = "subject\n\ncommit https://github.com/torvalds/linux/commit/" + MAINLINE_SHA + "\n\nbody\n"

    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.upstream_commits() == []


def test_upstream_commits_lowercases_and_collects_repeated_lines():
    body = f"subject\n\ncommit {MAINLINE_SHA.upper()}\ncommit {SOURCE_SHA}\n\nbody\n"

    header = CommitHeader.from_commit_body(commit_body=body)

    assert header.upstream_commits() == [MAINLINE_SHA, SOURCE_SHA]
    assert header.extract_upstream_name_and_sha() == (None, MAINLINE_SHA)


# --- extract_upstream_name_and_sha ---


def test_extract_upstream_mainline():
    header = CommitHeader(commit=MAINLINE_SHA)

    assert header.extract_upstream_name_and_sha() == (None, MAINLINE_SHA)


def test_extract_upstream_source():
    header = CommitHeader(commit="-", commit_source="centos-stream-9", commit_source_sha=SOURCE_SHA)

    assert header.extract_upstream_name_and_sha() == ("centos-stream-9", SOURCE_SHA)


def test_extract_upstream_source_with_mainline_known():
    """Both shas present: the source sha is what gets cherry-picked."""
    header = CommitHeader(commit=MAINLINE_SHA, commit_source="linux-stable", commit_source_sha=SOURCE_SHA)

    assert header.extract_upstream_name_and_sha() == ("linux-stable", SOURCE_SHA)


def test_extract_upstream_nothing_known():
    assert CommitHeader().extract_upstream_name_and_sha() == (None, None)
    assert CommitHeader(commit="-").extract_upstream_name_and_sha() == (None, None)


# --- regression: provenance tags must never look like a mainline anchor line ---


@pytest.mark.parametrize(
    "field,tag_name",
    [("commit_source", "commit-source"), ("commit_source_sha", "commit-source-sha")],
)
def test_source_tags_do_not_match_commit_anchor(field, tag_name):
    """check_kernel_commits.py anchors on ^commit <40hex>; the provenance tags
    commit-source / commit-source-sha must stay visually and semantically distinct."""
    header = CommitHeader(**{field: SOURCE_SHA})
    line = header.to_str()

    assert not re.match(r"^commit\s+[0-9a-fA-F]{40}$", line)
    assert line.startswith(tag_name)
