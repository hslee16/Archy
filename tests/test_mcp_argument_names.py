"""MCP refusals name the tool's argument, not the CLI flag (#1565)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.git_helpers import init_git_repo
from tests.mcp_helpers import call_tool


def _refusal(tool: str, args: dict) -> str:
    with pytest.raises(ToolError) as caught:
        call_tool(create_server(), tool, args)
    return str(caught.value).removeprefix(f"Error executing tool {tool}: ")


def _project(root: Path) -> Path:
    (root / "m.py").write_text("x = 1\n")
    (root / "sub").mkdir()
    return root


def test_an_unknown_since_value_is_refused_as_since(tmp_path: Path):
    init_git_repo(_project(tmp_path))
    args = {"path": str(tmp_path), "since": "zzzz"}

    message = _refusal("archy_what_to_refactor_next", args)

    assert message == "invalid since value 'zzzz': not a git ref and not a date git understands"


def test_churn_outside_a_repository_names_churn_and_a_resolved_path(tmp_path: Path):
    root = _project(tmp_path)
    unresolved = root / "sub" / ".."

    message = _refusal("archy_health", {"path": str(unresolved), "churn": True})
    cli = CliRunner().invoke(main, ["health", str(unresolved), "--churn"])

    why = f" needs git history, and {root.resolve()} is not inside a git repository"
    assert message == f"churn{why}"
    assert f"--churn{why}" in cli.output


def test_churn_with_no_commits_names_churn_and_a_resolved_path(tmp_path: Path):
    root = _project(tmp_path)
    init_git_repo(root)

    message = _refusal("archy_health", {"path": str(root / "sub" / ".."), "churn": True})

    assert message == f"churn needs history, and {root.resolve()} has no commits yet"


def test_max_chains_zero_is_refused_as_max_chains(tmp_path: Path):
    args = {"path": str(_project(tmp_path)), "files": ["m.py"], "max_chains": 0}

    message = _refusal("archy_impact", args)

    assert message == "max_chains must be negative (for all) or positive (for a limit); got 0"


@pytest.mark.parametrize(
    ("tool", "extra"), [("archy_health", {}), ("archy_impact", {"mode": "affected"})]
)
def test_since_outside_a_repository_is_refused_as_since(tmp_path: Path, tool: str, extra: dict):
    root = _project(tmp_path)
    args = {"path": str(root / "sub" / ".."), "since": "HEAD", **extra}

    assert _refusal(tool, args) == _outside(root, "since")


def test_diff_since_outside_a_repository_is_refused_as_since(tmp_path: Path):
    root = _project(tmp_path)
    path = str(root / "sub" / "..")

    _content, wire = call_tool(create_server(), "archy_diff", {"path": path, "since": "HEAD"})
    cli = CliRunner().invoke(main, ["diff", path, "--since", "HEAD"])

    assert wire is not None
    assert wire.get("result", wire)["error"] == _outside(root, "since")
    assert _outside(root, "--since") in cli.output


def _outside(root: Path, name: str) -> str:
    return (
        f"{root.resolve()} is not inside a git repository (or git is unavailable); "
        f"{name} compares against a git ref."
    )


def test_a_test_module_set_aside_says_which_argument_censuses_it(tmp_path: Path):
    """A status is not a refusal, and still must not name a flag (#1804)."""
    (tmp_path / "pkg" / "tests").mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "tests" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "tests" / "test_it.py").write_text("def test_x(): ...\n")
    args = {"path": str(tmp_path), "module": "pkg.tests.test_it"}

    _, aside = call_tool(create_server(), "archy_module_view", args)
    _, counted = call_tool(create_server(), "archy_module_view", {**args, "include_tests": True})
    cli = CliRunner().invoke(main, ["conventions", str(tmp_path), "--module", "pkg.tests.test_it"])

    assert aside is not None
    assert counted is not None
    assert aside["status"] == "set aside: a test module -- pass include_tests=True to census it"
    assert counted["status"] == "censused"
    assert "pass --include-tests to census it" in cli.output
