"""Refusals that could be deleted with the suite still green (#704).

The directory ones carry weight: without them a mistyped path is created on disk
(the cache's parent) and the empty tree scores as a perfect project (#552).
Named `test_mcp_*` so the mcp 2.x CI job runs it too.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_graph
from tests.mcp_helpers import _PROJECT_PATH_ARGS
from tests.mcp_helpers import call_tool as _call_tool


@pytest.fixture
def project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("X = 1\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("tool", sorted(_PROJECT_PATH_ARGS))
def test_every_tool_refuses_a_directory_that_does_not_exist(tool: str, tmp_path: Path):
    missing = tmp_path / "typo"

    with pytest.raises(ToolError) as caught:
        _call_tool(create_server(), tool, {"path": str(missing), **_PROJECT_PATH_ARGS[tool]})

    assert str(caught.value).endswith(f"Directory '{missing}' does not exist.")
    assert not missing.exists()


@pytest.mark.parametrize("tool", sorted(_PROJECT_PATH_ARGS))
def test_every_tool_refuses_a_file_given_as_the_project(tool: str, project: Path):
    file = project / "pkg" / "a.py"

    with pytest.raises(ToolError) as caught:
        _call_tool(create_server(), tool, {"path": str(file), **_PROJECT_PATH_ARGS[tool]})

    assert str(caught.value).endswith(f"Directory '{file}' is a file.")


def test_a_negative_graph_depth_is_refused_and_zero_is_not(project: Path):
    arguments = {"path": str(project), "focus": ["pkg.a"]}
    with pytest.raises(ValueError, match=r"^depth must be >= 0; got -1$"):
        run_graph(
            project,
            response_format="summary",
            focus=["pkg.a"],
            depth=-1,
            internal_only=True,
            max_nodes=500,
            top_n=20,
        )

    with pytest.raises(ToolError) as caught:
        _call_tool(create_server(), "archy_graph", {**arguments, "depth": -1})

    assert str(caught.value).endswith("depth must be >= 0; got -1")
    _content, payload = _call_tool(create_server(), "archy_graph", {**arguments, "depth": 0})
    assert payload is not None


# `focus` unset: the path that used to skip direction and depth, so each bad value
# was accepted and silently ignored (#779). `max_nodes` and `top_n` are each checked
# by only one of the two no-focus paths, so a "summary" call never saw a bad
# `max_nodes` and a "full" call never saw a bad `top_n`.
_BAD_GRAPH_ARGUMENTS = [
    ("direction", "sideways", "direction must be 'in', 'out', or 'both'; got 'sideways'"),
    ("depth", -5, "depth must be >= 0; got -5"),
    ("max_nodes", 0, "max_nodes must be >= 1; got 0"),
    ("top_n", 0, "top_n must be >= 1; got 0"),
]


@pytest.mark.parametrize("response_format", ["summary", "full"])
@pytest.mark.parametrize(("name", "value", "message"), _BAD_GRAPH_ARGUMENTS)
def test_a_bad_graph_argument_is_refused_without_focus(
    project: Path, name: str, value: str | int, message: str, response_format: str
):
    arguments = {"response_format": response_format, name: value}
    direct: dict[str, str | int] = {"depth": 2, "direction": "both", "max_nodes": 500, "top_n": 20}
    direct.update({name: value})

    with pytest.raises(ValueError, match=f"^{re.escape(message)}$") as direct_error:
        run_graph(
            project,
            response_format=response_format,
            direction=str(direct["direction"]),
            depth=int(direct["depth"]),
            internal_only=True,
            max_nodes=int(direct["max_nodes"]),
            top_n=int(direct["top_n"]),
        )
    with pytest.raises(ToolError) as tool_error:
        _call_tool(create_server(), "archy_graph", {"path": str(project), **arguments})

    assert str(direct_error.value) == message
    assert str(tool_error.value).endswith(message)


def test_the_graph_defaults_and_boundary_values_are_still_accepted(project: Path):
    # The fixture is two modules (`pkg`, `pkg.a`) and no imports.
    for arguments, shape in (
        ({}, {"module_count": 2, "internal_edge_count": 0}),
        ({"response_format": "full"}, {"nodes": 2, "edges": 0}),
        # Each boundary value in a mode that reads it (#1964).
        ({"top_n": 1}, {"module_count": 2, "internal_edge_count": 0}),
        ({"focus": ["pkg"], "depth": 0, "direction": "in"}, {"nodes": 1, "edges": 0}),
        ({"response_format": "full", "max_nodes": 2}, {"nodes": 2, "edges": 0}),
    ):
        _content, payload = _call_tool(
            create_server(), "archy_graph", {"path": str(project), **arguments}
        )
        assert payload is not None
        result = payload["result"]
        got = (
            {"nodes": len(result["nodes"]), "edges": len(result["edges"])}
            if "nodes" in result
            else {k: result[k] for k in shape}
        )
        assert got == shape
