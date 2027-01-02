"""Repositories the tests make start no background git work (#2258)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.git_helpers import git, init_git_repo


def test_a_commit_in_a_test_repository_starts_no_maintenance(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "a.py").write_text("x = 1\n")
    git(tmp_path, "add", "a.py")

    done = subprocess.run(
        ["git", "commit", "-m", "first"],
        cwd=tmp_path,
        env={**os.environ, "GIT_TRACE": "1"},
        check=True,
        capture_output=True,
        text=True,
    )

    # The trace is on: it names the commit itself.
    assert "git commit" in done.stderr
    assert "maintenance run" not in done.stderr
    assert "gc --auto" not in done.stderr
