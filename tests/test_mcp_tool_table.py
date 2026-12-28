"""The registration table: which tools the server advertises, in what order, as what."""

from __future__ import annotations

import asyncio
import subprocess
import sys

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


def test_the_work_behind_the_tools_does_not_load_the_sdk() -> None:
    code = "import sys, archy.mcp_runs; print(any(m.split('.')[0] == 'mcp' for m in sys.modules))"
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert ran.stdout.strip() == "False"
