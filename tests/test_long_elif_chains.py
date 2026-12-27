"""Regression tests for long flat `elif` dispatch chains (#1872)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.conventions import compute_conventions
from archy.health_walk import module_functions
from tests.conventions_helpers import _project
from tests.git_helpers import git, init_git_repo


def _branch_count() -> int:
    return max(2_000, sys.getrecursionlimit() + 1)


def _module_chain(branches: int) -> str:
    lines = ["import sys", "a = len(sys.argv)", "if a == 0:", "    x = 0"]
    for branch in range(1, branches):
        lines.append(f"elif a == {branch}:")
        if branch == branches - 1:
            lines.extend(["    def deep():", "        return 1"])
        else:
            lines.append(f"    x = {branch}")
    return "\n".join(lines) + "\n"


def _function_chain(branches: int) -> str:
    lines = ["import sys", "def f(a):", "    if a == 0:", "        return 0"]
    for branch in range(1, branches):
        lines.append(f"    elif a == {branch}:")
        if branch == branches - 1:
            lines.append("        sys.exit(1)")
        else:
            lines.append(f"        return {branch}")
    return "\n".join(lines) + "\n"


def _elif_depth(node: ast.If) -> int:
    depth = 1
    while len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
        node = node.orelse[0]
        depth += 1
    return depth


def _checked_module_tree(branches: int) -> ast.Module:
    tree = ast.parse(_module_chain(branches))
    start = tree.body[2]
    assert isinstance(start, ast.If)
    assert _elif_depth(start) == branches
    assert branches > sys.getrecursionlimit()
    return tree


def _checked_function_source(branches: int) -> str:
    source = _function_chain(branches)
    tree = ast.parse(source)
    function = tree.body[1]
    assert isinstance(function, ast.FunctionDef)
    start = function.body[0]
    assert isinstance(start, ast.If)
    assert _elif_depth(start) == branches
    assert branches > sys.getrecursionlimit()
    return source


def test_module_functions_finishes_a_long_module_level_chain():
    found = module_functions(_checked_module_tree(_branch_count()))
    assert [(name, is_method) for name, _, is_method in found] == [("deep", False)]


def test_conventions_finishes_a_long_function_level_chain(tmp_path: Path):
    root = _project(tmp_path, {"cli.py": _checked_function_source(_branch_count())})
    report = compute_conventions(root)
    assert [(g.function, g.code, g.control) for g in report.gates] == [("f", 1, "param:a")]


def test_health_cli_finishes_a_long_module_level_chain(tmp_path: Path):
    root = _project(tmp_path, {"m.py": _module_chain(_branch_count())})
    result = CliRunner().invoke(main, ["health", str(root)])
    assert result.exit_code == 0, result.output


def test_hotspots_cli_finishes_a_long_module_level_chain(tmp_path: Path):
    root = _project(tmp_path, {"m.py": _module_chain(_branch_count())})
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "one")
    result = CliRunner().invoke(main, ["hotspots", str(root), "--functions", "pkg/m.py"])
    assert result.exit_code == 0, result.output
    assert "deep" in result.output


@pytest.mark.parametrize(
    "extra",
    [[], ["--module", "pkg.cli"], ["--emit-headers"]],
    ids=["report", "module-view", "headers"],
)
def test_conventions_cli_finishes_a_long_function_level_chain(tmp_path: Path, extra: list[str]):
    root = _project(tmp_path, {"cli.py": _function_chain(_branch_count())})
    result = CliRunner().invoke(main, ["conventions", str(root), *extra])
    assert result.exit_code == 0, result.output


def test_brief_cli_finishes_a_long_function_level_chain(tmp_path: Path):
    root = _project(tmp_path, {"cli.py": _function_chain(_branch_count())})
    result = CliRunner().invoke(main, ["brief", str(root)])
    assert result.exit_code == 0, result.output
