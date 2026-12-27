"""`diff --since REF` names how many Python files differ, so an empty change is no pass (#1188)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`pkg` with two modules, committed and clean."""
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    for name in ("__init__", "a", "b"):
        (root / "pkg" / f"{name}.py").write_text("")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _diff(repo: Path, *args: str) -> str:
    result = CliRunner().invoke(main, ["diff", str(repo), "--since", "HEAD", *args])
    assert result.exit_code == 0, result.output
    return result.output


def test_a_clean_tree_says_nothing_was_compared(repo: Path):
    assert "# no Python files differ from HEAD; there was nothing to compare" in _diff(repo)


def test_a_changed_file_gives_a_different_headline(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")

    out = _diff(repo)

    assert "# 1 Python file(s) differ from HEAD" in out
    assert "nothing to compare" not in out


def test_the_count_is_in_the_json(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")
    (repo / "pkg" / "new.py").write_text("")
    (repo / "pkg" / "b.py").unlink()

    since = json.loads(_diff(repo, "--format", "json"))["since_change"]

    assert since["files"] == 3, "a modified, new.py added and b.py removed"
    assert since["ref"] == "HEAD"


def test_a_non_python_change_is_not_counted(repo: Path):
    (repo / "README.md").write_text("x")

    assert json.loads(_diff(repo, "--format", "json"))["since_change"]["files"] == 0


def test_a_baseline_file_run_has_no_count(repo: Path):
    base = repo / "base.json"
    CliRunner().invoke(main, ["snapshot", str(repo), "--findings-only", "--out", str(base)])
    result = CliRunner().invoke(
        main, ["diff", str(repo), "--baseline", str(base), "--format", "json"]
    )

    assert json.loads(result.output)["since_change"] is None


def test_the_mcp_payload_carries_it_on_the_wire(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")

    _, structured = call_tool(create_server(), "archy_diff", {"path": str(repo), "since": "HEAD"})

    assert structured is not None
    assert structured["result"]["since_change"]["files"] == 1


def test_the_mcp_strict_path_keeps_it(repo: Path):
    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(repo), "since": "HEAD", "strict": True}
    )

    assert structured is not None
    assert structured["result"]["since_change"]["files"] == 0
