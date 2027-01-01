"""An argument the selected mode does not read is refused, not ignored (#1964)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.mcp_helpers import call_tool


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("from pkg import b\n")
    (root / "pkg" / "b.py").write_text("")
    return root


def _refusal(tool: str, args: dict) -> str:
    with pytest.raises(ToolError) as refused:
        call_tool(create_server(), tool, args)
    return str(refused.value)


@pytest.mark.parametrize(
    ("tool", "args", "said"),
    [
        ("archy_score", {"last_n": -1}, "last_n needs view='history'"),
        ("archy_score", {"last_n": 3, "compare_to": "HEAD"}, "last_n needs view='history'"),
        ("archy_score", {"strict_tolerance": 0}, "strict_tolerance needs strict=true"),
        ("archy_score", {"view": "history", "record": True}, "record needs view='current'"),
        ("archy_score", {"view": "history", "strict": True}, "strict needs view='current'"),
        (
            "archy_score",
            {"view": "history", "internal_only": False},
            "internal_only=False needs view='current'",
        ),
        (
            "archy_score",
            {"view": "history", "strict_tolerance": 0},
            "strict_tolerance needs view='current'",
        ),
        (
            "archy_check",
            {"contracts_config_path": "nomatch_zzz"},
            "contracts_config_path needs contracts=true",
        ),
        ("archy_graph", {"depth": 1}, "depth needs focus"),
        ("archy_graph", {"direction": "in"}, "direction needs focus"),
        ("archy_graph", {"internal_only": False}, "internal_only needs focus"),
        ("archy_graph", {"max_nodes": 1}, "max_nodes needs response_format='full'"),
        ("archy_graph", {"focus": ["pkg.a"], "max_nodes": 1}, "max_nodes needs"),
        ("archy_graph", {"focus": ["pkg.a"], "top_n": 1}, "top_n needs"),
        ("archy_graph", {"response_format": "full", "top_n": 1}, "top_n needs"),
        ("archy_dsm", {"focus_depth": 3}, "focus_depth needs focus"),
        ("archy_health", {"files": []}, "pass at least one file"),
        (
            "archy_simulate",
            {"add": [{"from": "pkg.b", "to": "pkg.a", "extra": 1}]},
            "extra",
        ),
    ],
)
def test_an_argument_the_call_would_not_read_is_refused(
    tmp_path: Path, tool: str, args: dict, said: str
):
    root = _project(tmp_path)

    assert said in _refusal(tool, {"path": str(root)} | args)


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("archy_score", {"view": "history", "last_n": 3}),
        ("archy_score", {"strict": True, "strict_tolerance": 0.5}),
        ("archy_graph", {"focus": ["pkg.a"], "depth": 1, "direction": "in"}),
        ("archy_graph", {"focus": ["pkg.a"], "internal_only": False}),
        ("archy_graph", {"response_format": "full", "max_nodes": 100, "internal_only": False}),
        ("archy_graph", {"top_n": 3}),
        ("archy_dsm", {"focus": "pkg.a", "focus_depth": 3}),
        ("archy_simulate", {"add": [{"from": "pkg.b", "to": "pkg.a"}]}),
    ],
)
def test_the_mode_that_reads_the_argument_accepts_it(tmp_path: Path, tool: str, args: dict):
    root = _project(tmp_path)

    _content, wire = call_tool(create_server(), tool, {"path": str(root)} | args)

    assert wire is not None
