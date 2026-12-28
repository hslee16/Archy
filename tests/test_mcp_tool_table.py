"""The registration table: which tools the server advertises, in what order, as what."""

from __future__ import annotations

import asyncio

from archy import mcp_tool_descriptions as descriptions
from archy.mcp import create_server


def test_tools_are_advertised_in_order_each_with_its_own_description():
    """Clients show `tools/list` in order, and a row carrying another tool's
    description still registers, so both are written out here by name."""
    tools = asyncio.run(create_server().list_tools())
    names = [
        "score",
        "cycles",
        "check",
        "impact",
        "snapshot",
        "diff",
        "simulate",
        "graph",
        "what_to_refactor_next",
        "dsm",
        "duplicates",
        "conventions",
        "module_view",
        "brief",
        "health",
    ]
    assert [(tool.name, tool.description) for tool in tools] == [
        (f"archy_{name}", getattr(descriptions, f"ARCHY_{name.upper()}_DESCRIPTION"))
        for name in names
    ]
