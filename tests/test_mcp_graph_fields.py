"""`archy_graph` full carries the CLI dump's per-edge and per-node facts (#1962)."""

from __future__ import annotations

from pathlib import Path

from archy.mcp import create_server
from tests.mcp_helpers import call_tool


def test_the_full_graph_says_which_import_is_deferred_and_how_complex_a_module_is(
    tmp_path: Path,
):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text(
        "import os\n"
        "from pkg import b\n"
        "def f(x):\n"
        "    if x:\n"
        "        from pkg import c\n"
        "    b.g()\n"
        "    b.g()\n"
    )
    (tmp_path / "pkg" / "b.py").write_text("def g():\n    pass\n")
    (tmp_path / "pkg" / "c.py").write_text("")

    _content, wire = call_tool(
        create_server(),
        "archy_graph",
        {"path": str(tmp_path), "response_format": "full", "internal_only": False},
    )

    assert wire is not None
    graph = wire.get("result", wire)
    edges = {e["target"]: e for e in graph["edges"] if e["source"] == "pkg.a"}
    assert (edges["pkg.b"]["deferred"], edges["pkg.b"]["call_count"]) == (False, 2)
    assert (edges["pkg.c"]["deferred"], edges["pkg.c"]["call_count"]) == (True, 0)
    nodes = {n["id"]: n for n in graph["nodes"]}
    fields = ("function_count", "cc_sum", "cc_max", "cc_mean")
    # `f` is 1 plus its one `if`.
    assert [nodes["pkg.a"][k] for k in fields] == [1, 2, 2, 2.0]
    assert [nodes["os"][k] for k in fields] == [None, None, None, None]
