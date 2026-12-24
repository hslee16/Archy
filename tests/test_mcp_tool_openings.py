"""Each tool description opens with the words an agent searches for (#1195).

Clients with tool search load only tool names at session start and match a query
against the front of each description, so a trigger buried further in is never
seen.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from archy.mcp import create_server

_OPENING = 200

_QUERIES = {
    "new import cycle after my edit": "archy_diff",
    "which tests does this change affect": "archy_impact",
    "what depends on this module": "archy_graph",
    "does this import break a layer rule": "archy_check",
    "would adding an import create a cycle": "archy_simulate",
    "find circular imports": "archy_cycles",
    "save a baseline before editing": "archy_snapshot",
    "code quality score": "archy_score",
    "overview of an unfamiliar repository": "archy_brief",
    "naming conventions before adding a class": "archy_conventions",
    "is this module unused": "archy_module_view",
    "what should I refactor next": "archy_what_to_refactor_next",
    "find duplicate code": "archy_duplicates",
    "design structure matrix back-edges": "archy_dsm",
    "long complex nested functions code smells": "archy_health",
}

_FILLER = {"a", "an", "this", "my", "the", "of", "is", "i", "does"}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower())) - _FILLER


def _tools() -> list:
    return asyncio.run(create_server().list_tools())


def test_every_tool_has_a_query() -> None:
    assert sorted(_QUERIES.values()) == sorted(tool.name for tool in _tools())


@pytest.mark.parametrize(("query", "expected"), _QUERIES.items())
def test_a_search_on_the_openings_finds_the_tool(query: str, expected: str) -> None:
    """Ranked by how many query words the opening holds; the tool must win alone."""
    hits = {
        tool.name: len(_words(query) & _words((tool.description or "")[:_OPENING]))
        for tool in _tools()
    }
    best = max(hits.values())

    assert [name for name, count in hits.items() if count == best] == [expected], hits


def test_the_tool_list_order_is_the_same_every_time() -> None:
    """The MCP specification asks for a deterministic `tools/list`."""
    first = [tool.name for tool in _tools()]

    assert [tool.name for tool in _tools()] == first
    assert len(first) == len(set(first))
