"""One name per concept across the MCP tools, by adding aliases and removing nothing (#1966)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("def f():\n    return 1\n")
    (root / "pkg" / "b.py").write_text("import pkg.a\n")
    (root / "pkg" / "bad.py").write_text("def (:\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    return root


def _call(tool: str, arguments: dict) -> dict:
    _content, wire = call_tool(create_server(), tool, arguments)
    assert wire is not None
    return wire.get("result", wire)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("archy_score", {}),
        ("archy_cycles", {}),
        ("archy_snapshot", {}),
        ("archy_simulate", {"add": [{"from": "pkg.a", "to": "pkg.b"}]}),
        ("archy_graph", {}),
        ("archy_graph", {"response_format": "full"}),
        ("archy_graph", {"response_format": "full", "max_nodes": 1}),
        ("archy_graph", {"focus": ["pkg.a"]}),
        ("archy_graph", {"focus": ["no.such.module"]}),
        ("archy_dsm", {}),
        ("archy_impact", {"files": ["pkg.a"]}),
        ("archy_what_to_refactor_next", {}),
        ("archy_duplicates", {}),
        ("archy_conventions", {}),
        ("archy_module_view", {"module": "pkg.a"}),
        ("archy_brief", {}),
        ("archy_health", {}),
    ],
)
def test_a_skipped_file_is_named_the_same_way_everywhere(
    tmp_path: Path, tool: str, arguments: dict
):
    root = _project(tmp_path)

    answer = _call(tool, {"path": str(root)} | arguments)

    assert list(answer["unparsed_files"]) == ["pkg/bad.py"]


def test_every_tool_that_reports_a_skip_also_says_unparsed_files():
    """A new spelling of the skip list has to come with `unparsed_files`."""
    spellings = ("parse_errors", "unparsed_modules", "skipped")
    for tool in asyncio.run(create_server().list_tools()):
        schema = tool.model_dump(by_alias=True)["outputSchema"]
        # `SmellDiff.skipped` sits in a diff answer, which names the files itself, and
        # `AppliedDelta.skipped` lists edges, not files.
        other = ("SmellDiff", "AppliedDelta")
        nested = [m for k, m in schema.get("$defs", {}).items() if k not in other]
        models = [schema, *nested]
        for model in models:
            fields = model.get("properties", {})
            if any(name in fields for name in spellings):
                assert "unparsed_files" in fields, (tool.name, model.get("title"))


@pytest.mark.parametrize(
    ("tool", "spellings", "arguments"),
    [
        ("archy_graph", ({"focus_depth": 0}, {"depth": 0}), {"focus": ["pkg.b"]}),
        (
            "archy_impact",
            ({"focus_depth": 1}, {"depth": 1}),
            {"mode": "affected", "files": ["pkg.a"]},
        ),
        ("archy_dsm", ({"depth": 0}, {"focus_depth": 0}), {"focus": "pkg.b"}),
        ("archy_dsm", ({"focus": ["pkg.b"]}, {"focus": "pkg.b"}), {}),
        ("archy_diff", ({"baseline_path": "saved.json"}, {"baseline": "saved.json"}), {}),
        ("archy_dsm", ({"baseline": "saved.json"}, {"baseline_path": "saved.json"}), {}),
    ],
)
def test_an_alias_answers_as_the_name_does(
    tmp_path: Path, tool: str, spellings: tuple[dict, dict], arguments: dict
):
    root = _project(tmp_path)
    arguments = {"path": str(root)} | arguments
    alias, name = spellings

    assert _call(tool, arguments | alias) == _call(tool, arguments | name)


@pytest.mark.parametrize(
    ("tool", "arguments", "said"),
    [
        (
            "archy_graph",
            {"focus": ["pkg.a"], "depth": 1, "focus_depth": 3},
            "another name for depth",
        ),
        (
            "archy_dsm",
            {"focus": "pkg.a", "focus_depth": 2, "depth": 3},
            "another name for focus_depth",
        ),
        (
            "archy_diff",
            {"baseline": "a.json", "baseline_path": "b.json"},
            "another name for baseline",
        ),
        ("archy_graph", {"focus": ["pkg.a"], "focus_depth": -1}, "focus_depth must be >= 0"),
        ("archy_dsm", {"focus": "pkg.a", "depth": -1}, "depth must be >= 0"),
        ("archy_dsm", {"focus": ["pkg.a", "pkg.b"]}, "focus takes one module here; got 2"),
        ("archy_dsm", {"focus": []}, "focus takes one module here; got 0"),
        # A refusal names the argument the caller passed.
        ("archy_graph", {"focus_depth": 1}, "focus_depth needs focus"),
        ("archy_impact", {"files": ["pkg.a"], "focus_depth": 2}, "focus_depth needs mode"),
        ("archy_dsm", {"depth": 2}, "depth needs focus"),
        ("archy_dsm", {"baseline": "/etc/hosts"}, "baseline must be a path inside"),
        ("archy_diff", {"baseline_path": "/etc/hosts"}, "baseline_path must be a path inside"),
    ],
)
def test_two_values_for_one_thing_are_refused(
    tmp_path: Path, tool: str, arguments: dict, said: str
):
    root = _project(tmp_path)

    with pytest.raises(ToolError, match=said.replace(">=", ">=")):
        call_tool(create_server(), tool, {"path": str(root)} | arguments)
