"""A committed link that leaves the tree is a one-line refusal under `--since` (#1237)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_diff
from tests.git_helpers import git, init_git_repo

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX symlinks")

_REASON = "could not extract 'HEAD' from git: 'pkg/hosts' is a link to an absolute path"


def test_both_surfaces_name_the_link_instead_of_raising(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    os.symlink("/etc/hosts", tmp_path / "pkg" / "hosts")
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")

    result = CliRunner().invoke(main, ["diff", str(tmp_path), "--since", "HEAD"])
    payload = run_diff(tmp_path, since="HEAD").model_dump()

    assert result.exit_code == 2, result.output
    assert f"Error: {_REASON}" in result.output.splitlines()
    assert payload["error"] == _REASON
