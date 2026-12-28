"""Pin the installer's tool list and permission patterns against the server.

The Claude permission seed is only correct if `base.TOOL_NAMES` matches the
tools the MCP server actually registers. This test asks a built server for them
so the two cannot drift: add a tool to the server without updating the installer
and this fails.
"""

from __future__ import annotations

import asyncio

from archy.install.base import TOOL_NAMES, permission_patterns
from archy.mcp import create_server


def _server_tool_names() -> set[str]:
    return {tool.name for tool in asyncio.run(create_server().list_tools())}


def test_tool_names_match_server():
    assert set(TOOL_NAMES) == _server_tool_names()


def test_tool_names_has_no_duplicates():
    assert len(TOOL_NAMES) == len(set(TOOL_NAMES))


def test_permission_patterns_shape():
    patterns = permission_patterns()
    assert len(patterns) == len(TOOL_NAMES)
    assert all(p.startswith("mcp__archy__archy_") for p in patterns)
    assert "mcp__archy__archy_score" in patterns
