"""Tests for run_interdiff.py's upstream commit lookup."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from run_interdiff import extract_upstream_hash  # noqa: E402

MAINLINE_SHA = "a" * 40
SOURCE_SHA = "b" * 40
SOURCE_TAGS = f"commit-source centos-stream-9\ncommit-source-sha {SOURCE_SHA}\n"


@pytest.mark.parametrize(
    "header, expected",
    [
        (f"commit {MAINLINE_SHA}\n", MAINLINE_SHA),
        # Both known: mainline stays the reference, in either tag order.
        (f"{SOURCE_TAGS}commit {MAINLINE_SHA}\n", MAINLINE_SHA),
        (f"commit {MAINLINE_SHA}\n{SOURCE_TAGS}", MAINLINE_SHA),
        # Source-only: compared with its source instead of being skipped.
        (f"{SOURCE_TAGS}commit -\n", SOURCE_SHA),
        ("commit -\n", None),
        ("", None),
    ],
)
def test_extract_upstream_hash(header, expected):
    assert extract_upstream_hash(f"subsys: fix\n\njira VULN-1\n{header}\nbody\n") == expected
