"""Git and the scan can spell the same project directory differently (#1950)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.gitlog import changed_python_since, git_churn
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = tmp_path / "base"
    repo.mkdir()
    upper = tmp_path / "BASE"
    if not upper.is_dir():
        pytest.skip("this file system distinguishes letter case")
    init_git_repo(repo)
    (repo / "pkg").mkdir()
    (repo / "pkg/__init__.py").write_text("")
    file = repo / "pkg/core.py"
    file.write_text("x = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "one")
    file.write_text("x = 2\n")
    return upper


def test_affected_names_the_change(project: Path):
    result = CliRunner().invoke(main, ["affected", str(project), "--since", "HEAD", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["changed"] == ["pkg.core"]


def test_mcp_affected_names_the_change(project: Path):
    args = {"path": str(project), "mode": "affected", "since": "HEAD"}
    _, payload = call_tool(create_server(), "archy_impact", args)
    assert payload is not None
    assert payload["result"]["changed"] == ["pkg.core"]


def test_diff_can_scan_the_ref(project: Path):
    result = CliRunner().invoke(main, ["diff", str(project), "--since", "HEAD"])
    assert result.exit_code == 0, result.output
    assert "1 Python file(s) differ" in result.output


def test_churn_and_deletions_under_a_subdirectory(project: Path):
    scanned = project / "PKG"
    file = scanned / "core.py"
    file.unlink()
    assert changed_python_since(scanned, "HEAD").removed == ("core.py",)
    assert (git_churn(scanned) or {}).get(str(file.resolve())) == 1


def test_distinct_sibling_stays_outside(tmp_path: Path):
    init_git_repo(tmp_path)
    lower = tmp_path / "pkg"
    lower.mkdir()
    upper = tmp_path / "PKG"
    if upper.is_dir():
        pytest.skip("this file system ignores letter case")
    upper.mkdir()
    (upper / "core.py").write_text("x = 1\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    (upper / "core.py").write_text("x = 2\n")
    assert changed_python_since(lower, "HEAD").present == ()
