"""A dead `health.paths` glob is refused by snapshot and every diff surface (#1608)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers_config import health_rules
from archy.mcp import create_server
from archy.smell_diff import collect_smells
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

DEAD = (
    "health:\n"
    "  paths:\n"
    '    "nomatch/**":\n'
    "      smells:\n"
    '        "Complex Conditional": {enabled: false}\n'
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text("def f(a, b, c):\n    if a and b and c:\n        return 1\n")
    (root / "archy.yaml").write_text(DEAD)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "dead glob")
    return root


def test_collect_smells_refuses_a_dead_section(project: Path):
    with pytest.raises(ValueError, match=r"nomatch/\*\*"):
        collect_smells(project, thresholds=health_rules(project))


@pytest.mark.parametrize("command", ["snapshot", "diff"])
def test_cli_refuses_a_dead_section(project: Path, command: str):
    args = [command, str(project)] + (["--since", "HEAD"] if command == "diff" else [])

    result = CliRunner().invoke(main, args)

    assert result.exit_code == 2, result.output
    assert "nomatch/**" in result.output
    assert "matches no Python file" in result.output
    assert "Traceback" not in result.output


def test_mcp_diff_reports_a_dead_section(project: Path):
    server = create_server()

    _, structured = call_tool(server, "archy_diff", {"path": str(project), "since": "HEAD"})

    assert structured is not None
    error = structured.get("error") or structured.get("result", {}).get("error")
    assert error is not None
    assert "nomatch/**" in error
    assert "matches no Python file" in error
