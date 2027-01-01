"""Every user-facing count of the MCP tools matches what the server registers (#1255).

The counts are hand-written, so `archy_health` arriving as the fifteenth tool left
four of them saying 14. Deriving each one from `list_tools()` is what makes the next
added tool fail here instead of shipping a wrong number. Named `test_mcp_*` so the
mcp 2.x CI job runs it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from archy.install.base import ASKS_FIRST
from archy.mcp import create_server
from tests.mcp_helpers import _list_tools

ROOT = Path(__file__).resolve().parents[1]


def _count() -> int:
    return len(_list_tools(create_server()))


def _read(*parts: str) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_the_install_doc_counts_the_allowlisted_tools():
    said = re.search(
        r"each of the (\d+) read-only `mcp__archy__\*` tools", _read("docs", "INSTALL.md")
    )

    assert said, "the sentence that counts the allowlisted tools is gone"
    assert int(said[1]) == _count() - len(ASKS_FIRST)


def test_the_plugin_readme_counts_the_doubled_tool_descriptions():
    readme = _read("plugins", "claude", "README.md")
    said = re.search(r"the agent sees (\d+) tool descriptions instead of (\d+)", readme)

    assert said, "the sentence that counts the doubled descriptions is gone"
    assert int(said[2]) == _count()
    assert int(said[1]) == 2 * _count(), "a double registration lists every tool twice"


def test_the_marketplace_listing_counts_the_tools():
    listing = json.loads(_read(".claude-plugin", "marketplace.json"))
    said = re.search(r"Exposes (\d+) MCP tools", listing["plugins"][0]["description"])

    assert said, "the marketplace description no longer counts the tools"
    assert int(said[1]) == _count()


def test_the_mcp_module_docstring_names_every_registered_tool():
    docstring = _read("src", "archy", "mcp.py").split('"""')[1]
    listed = re.search(r"\((`archy_[^)]*`archy_brief`)", docstring)

    assert listed, "the docstring no longer enumerates the registered tools"
    named = set(re.findall(r"`(archy_[a-z_]+)`", listed[1]))
    registered = {tool.name for tool in _list_tools(create_server())}

    assert named == registered
