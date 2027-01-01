"""Project-wide metrics remain stable when focusing a graph."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.mcp import create_server
from tests.mcp_helpers import call_tool as _call_tool


@pytest.mark.parametrize(
    ("depth", "direction", "visible"),
    [
        (1, "both", {"pkg.a", "pkg.b", "pkg.c"}),
        (1, "out", {"pkg.a", "pkg.b"}),
        (0, "both", {"pkg.a"}),
    ],
)
def test_graph_focus_keeps_project_metrics(
    project_with_caller: Path, depth: int, direction: str, visible: set[str]
):
    """#2300: pkg.c -> pkg.a -> pkg.b, plus the isolated package node.

    Two of the four modules reach a (c and a itself). One of its three peers
    imports it, and it has one dependency and one importer, even when hidden.
    """
    _, structured = _call_tool(
        create_server(),
        "archy_graph",
        {
            "path": str(project_with_caller.resolve()),
            "response_format": "full",
            "focus": ["pkg.a"],
            "depth": depth,
            "direction": direction,
        },
    )
    assert structured is not None
    nodes = {n["id"]: n for n in structured["result"]["nodes"]}
    assert set(nodes) == visible
    a = nodes["pkg.a"]
    assert a["propagation_cost"] == 2 / 4
    assert a["instability"] == 1 / 2
    assert a["edit_risk"] == pytest.approx((2 / 4 * 1 / 3 * 1 / 2) ** (1 / 3))
