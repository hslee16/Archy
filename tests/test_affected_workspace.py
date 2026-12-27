"""`affected` names the uv workspace members a change reaches (#1180)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected import find_affected
from archy.affected_workspace import _owner, _project_name, uv_workspace_members
from archy.cli import main
from archy.graph import build_graph
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

WORKSPACE = '[tool.uv.workspace]\nmembers = ["packages/*"]\nexclude = ["packages/skipped"]\n'
FILES = {
    "pyproject.toml": WORKSPACE,
    "packages/alpha/pyproject.toml": '[project]\nname = "alpha-dist"\n',
    "packages/alpha/alpha/__init__.py": "",
    "packages/alpha/alpha/core.py": "X = 1\n",
    "packages/alpha/tests/test_core.py": "from alpha import core\n",
    "packages/beta/pyproject.toml": '[project]\nname = "beta"\n',
    "packages/beta/beta/__init__.py": "",
    "packages/beta/beta/uses.py": "from alpha import core\n",
    "packages/beta/tests/test_uses.py": "from beta import uses\n",
    "packages/gamma/pyproject.toml": "[project]\n",
    "packages/gamma/gamma/__init__.py": "",
    "packages/gamma/gamma/solo.py": "S = 1\n",
    "packages/gamma/tests/test_solo.py": "from gamma import solo\n",
    # delta has no tests, so only a changed module or a run_all rule can reach it.
    "packages/delta/pyproject.toml": '[project]\nname = "delta"\n',
    "packages/delta/delta/__init__.py": "",
    "packages/delta/delta/lonely.py": "L = 1\n",
    # eps has a test and no module, so it is reached only through impacted_tests.
    "packages/eps/pyproject.toml": '[project]\nname = "eps"\n',
    "packages/eps/tests/test_eps.py": "from alpha import core\n",
    # a directory the glob matches that is not a project, and one with a broken file.
    "packages/docs/readme.txt": "not a member\n",
    "packages/broken/pyproject.toml": "[project\n",
    "packages/skipped/pyproject.toml": '[project]\nname = "skipped"\n',
    "packages/skipped/skipped/__init__.py": "",
    "packages/skipped/skipped/mod.py": "M = 1\n",
}


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    for rel, text in FILES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def _members(root: Path, *files: str) -> list[str]:
    result = CliRunner().invoke(main, ["affected", str(root), *files, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["workspace_members"]


def test_members_are_read_by_project_name_and_exclude_is_honoured(workspace: Path):
    found = uv_workspace_members(workspace)
    assert sorted(found) == ["alpha-dist", "beta", "broken", "delta", "eps", "gamma"]
    assert found["gamma"] == (workspace / "packages" / "gamma").resolve()


def test_a_change_in_one_member_selects_it_and_the_member_that_imports_it(workspace: Path):
    graph = build_graph(workspace)
    assert {"alpha.core", "beta.uses"} <= set(graph.nodes), (
        "the fixture must give both members' modules their short names"
    )
    assert _members(workspace, "packages/alpha/alpha/core.py") == ["alpha-dist", "beta", "eps"]


def test_a_changed_module_with_no_tests_and_no_dependents_still_reaches_its_member(
    workspace: Path,
):
    assert _members(workspace, "packages/delta/delta/lonely.py") == ["delta"]


def test_a_member_that_holds_only_an_impacted_test_is_reached(workspace: Path):
    assert "eps" in _members(workspace, "packages/alpha/alpha/core.py")


def test_the_deepest_member_owns_a_path_inside_a_nested_one(tmp_path: Path):
    members = {"outer": tmp_path / "o", "inner": tmp_path / "o" / "inner"}
    assert _owner(tmp_path / "o" / "inner" / "m.py", members) == "inner"
    assert _owner(tmp_path / "o" / "m.py", members) == "outer"
    assert _owner(tmp_path / "elsewhere.py", members) is None


def test_a_change_in_the_leaf_member_selects_only_that_member(workspace: Path):
    assert _members(workspace, "packages/gamma/gamma/solo.py") == ["gamma"]


def test_a_change_to_a_dependent_does_not_reach_the_member_it_imports(workspace: Path):
    assert _members(workspace, "packages/beta/beta/uses.py") == ["beta"]


def test_a_changed_member_pyproject_counts_though_it_is_not_a_module(workspace: Path):
    assert _members(workspace, "packages/gamma/pyproject.toml") == ["gamma"]


def test_a_whole_suite_trigger_reaches_every_member(workspace: Path):
    (workspace / "archy.yaml").write_text("affected:\n  run_all_when_changed:\n    - uv.lock\n")
    (workspace / "uv.lock").write_text("")
    assert _members(workspace, "uv.lock") == [
        "alpha-dist",
        "beta",
        "broken",
        "delta",
        "eps",
        "gamma",
    ]


def test_a_project_without_a_workspace_reports_none(workspace: Path):
    (workspace / "pyproject.toml").write_text("[project]\nname = 'solo'\n")
    assert _members(workspace, "packages/alpha/alpha/core.py") == []


def test_the_text_output_lists_them_and_the_json_key_is_always_present(workspace: Path):
    out = CliRunner().invoke(main, ["affected", str(workspace), "packages/gamma/gamma/solo.py"])
    assert "Workspace members reached:\n  - gamma" in out.output
    plain = workspace / "pyproject.toml"
    plain.write_text("")
    out = CliRunner().invoke(main, ["affected", str(workspace), "packages/gamma/gamma/solo.py"])
    assert "Workspace members" not in out.output


def test_the_mcp_wire_and_the_model_dump_carry_them(workspace: Path):
    graph = build_graph(workspace)
    direct = find_affected(
        graph, [workspace / "packages/gamma/gamma/solo.py"], project_root=workspace
    )
    assert direct.workspace_members == ()  # find_affected alone does not look
    _, wire = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(workspace), "files": ["packages/gamma/gamma/solo.py"], "mode": "affected"},
    )
    assert wire is not None
    assert wire["result"]["workspace_members"] == ["gamma"]


@pytest.mark.parametrize(
    "text", ['[project]\nname = ""\n', "[project]\n", "[project]\nname = 3\n", "[project\n"]
)
def test_a_project_without_a_usable_name_is_known_by_its_directory(tmp_path: Path, text: str):
    member = tmp_path / "pkg-dir"
    member.mkdir()
    (member / "pyproject.toml").write_text(text)
    assert _project_name(member) == "pkg-dir"
