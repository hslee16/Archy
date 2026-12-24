"""`archy_impact` refuses an argument its mode would ignore (#1564)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs_graph import require_mode_arguments
from tests.mcp_helpers import call_tool

IGNORED = [
    ("depth", 1, "affected"),
    ("test_filter", "zzz/**", "affected"),
    ("co_change", True, "blast"),
    ("max_chains", 1, "blast"),
]


@pytest.mark.parametrize(("name", "value", "needs"), IGNORED)
def test_an_argument_of_the_other_mode_is_refused(
    acyclic_project: Path, name: str, value: object, needs: str
):
    mode = "blast" if needs == "affected" else "affected"
    message = f"{name} needs mode='{needs}'; got mode='{mode}'"
    with pytest.raises(ValueError) as direct:
        require_mode_arguments(mode, {name: True})
    assert str(direct.value) == message

    args = {"path": str(acyclic_project), "files": ["pkg/b.py"], "mode": mode, name: value}
    with pytest.raises(ToolError) as caught:
        call_tool(create_server(), "archy_impact", args)
    assert str(caught.value).endswith(message)


@pytest.mark.parametrize(
    "args",
    [
        {"mode": "blast", "max_chains": 1, "co_change": True},
        {"mode": "affected", "depth": 1, "test_filter": "pkg/a.py"},
        {"mode": "blast", "depth": None, "test_filter": None},
        {"mode": "affected", "co_change": False},
    ],
)
def test_a_mode_takes_its_own_arguments_and_the_defaults_of_the_other(
    acyclic_project: Path, args: dict
):
    call_tool(
        create_server(),
        "archy_impact",
        {"path": str(acyclic_project), "files": ["pkg/b.py"], **args},
    )


def test_blast_arguments_are_refused_beside_since(acyclic_project: Path):
    args = {"path": str(acyclic_project), "mode": "affected", "since": "HEAD", "co_change": True}

    with pytest.raises(ToolError, match="co_change needs mode='blast'"):
        call_tool(create_server(), "archy_impact", args)
