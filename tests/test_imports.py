"""Import-level regressions for the kt package.

The CI entry points must import under constrained environments; these tests
pin that down without needing to run the scripts themselves.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_commit_header_imports_with_stdlib_only():
    """jira_pr_check.py runs where only `jira` is pip-installed (kernel-src-tree
    validate-kernel-commits-comment.yml does `pip install jira`); kt.ktlib.commit_header
    and the ciq_tag module it imports must not need any third-party package.

    Python's -S disables site-packages, so any third-party import fails.
    """
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-S", "-c", "import kt.ktlib.commit_header"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
