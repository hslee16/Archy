"""Every MCP parameter is described, and the schema's constraints are the real ones (#1965)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.mcp_helpers import call_tool


def _parameters() -> list[tuple[str, str, dict]]:
    tools = [t.model_dump(by_alias=True) for t in asyncio.run(create_server().list_tools())]
    return [
        (t["name"], name, schema)
        for t in tools
        for name, schema in t["inputSchema"]["properties"].items()
    ]


def _with(key: str) -> list:
    return [
        pytest.param(tool, name, schema[key], id=f"{tool}-{name}")
        for tool, name, schema in _parameters()
        if key in schema
    ]


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("")
    return root


def _refusal(tool: str, arguments: dict) -> str:
    with pytest.raises(ToolError) as refused:
        call_tool(create_server(), tool, arguments)
    return str(refused.value)


def test_every_parameter_has_a_description():
    missing = [f"{tool}.{name}" for tool, name, s in _parameters() if not s.get("description")]

    assert missing == []


def test_the_closed_sets_and_bounds_are_advertised():
    schemas = {(tool, name): schema for tool, name, schema in _parameters()}

    assert schemas["archy_what_to_refactor_next", "lens"]["enum"] == [
        "fused",
        "behavioral",
        "structural",
    ]
    assert schemas["archy_impact", "mode"]["enum"] == ["blast", "affected"]
    assert schemas["archy_score", "strict_tolerance"]["maximum"] == 1
    assert len(_with("enum")) == 9
    assert len(_with("minimum")) == 16


@pytest.mark.parametrize(("tool", "name", "values"), _with("enum"))
def test_a_value_outside_the_advertised_set_is_refused(
    tmp_path: Path, tool: str, name: str, values: list[str]
):
    arguments = {"path": str(_project(tmp_path)), name: "no-such-value"}

    assert "no-such-value" in _refusal(tool, arguments)


@pytest.mark.parametrize(("tool", "name", "low"), _with("minimum"))
def test_a_value_under_the_advertised_minimum_is_refused(
    tmp_path: Path, tool: str, name: str, low: int
):
    arguments = {"path": str(_project(tmp_path)), name: low - 1}
    if tool == "archy_module_view":
        arguments["module"] = "pkg.a"

    assert name in _refusal(tool, arguments)


@pytest.mark.parametrize(
    ("tool", "said"),
    [
        ("archy_score", "0 to 1, higher is better"),
        ("archy_graph", "higher is riskier to edit"),
        ("archy_graph", "not a grade"),
        ("archy_what_to_refactor_next", "Higher means refactor sooner"),
        ("archy_diff", "above 0 is better"),
    ],
)
def test_a_score_says_which_way_is_better(tool: str, said: str):
    schemas = {t.name: t for t in asyncio.run(create_server().list_tools())}

    assert said in str(schemas[tool].model_dump(by_alias=True)["outputSchema"])
