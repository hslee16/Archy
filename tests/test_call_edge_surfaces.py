"""An edge made only by a call is located and named as one on every surface (#1205).

`pkg.x` imports `pkg` and calls `pkg.sub.foo()`, so the edge `pkg.x -> pkg.sub`
exists only through the call. It closes a cycle; the cycle output printed
`(line: ?)` for it, the MCP graph could not tell it from an import, and the graph
header counted it as an import edge.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_cycles, run_graph


def _project(root: Path) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from . import sub\n", encoding="utf-8")
    (pkg / "sub.py").write_text("from . import x\n\n\ndef foo():\n    pass\n", encoding="utf-8")
    (pkg / "x.py").write_text("import pkg\n\n\ndef go():\n    pkg.sub.foo()\n", encoding="utf-8")
    return root


def test_cycle_text_locates_a_call_only_edge(tmp_path: Path):
    root = _project(tmp_path)
    out = CliRunner().invoke(main, ["cycles", str(root)]).output
    assert "pkg/x.py:5: pkg.x -> pkg.sub  (call at line: 5)" in out
    assert "(line: ?)" not in out
    assert "pkg.sub -> pkg.x  (line: 1)" in out, "an import edge keeps its own wording"


def test_cycle_json_and_mcp_carry_the_call_line_and_kind(tmp_path: Path):
    root = _project(tmp_path)
    (cycle,) = json.loads(
        CliRunner().invoke(main, ["cycles", str(root), "--format", "json"]).output
    )
    call = next(e for e in cycle["edges"] if e["target"] == "pkg.sub" and e["source"] == "pkg.x")
    assert (call["kinds"], call["call_lines"], call["lines"]) == (["call"], [5], [])
    cycles = run_cycles(root, min_size=2, internal_only=True)
    assert isinstance(cycles, list)
    dumped = next(
        e
        for e in cycles[0].model_dump()["edges"]
        if (e["source"], e["target"]) == ("pkg.x", "pkg.sub")
    )
    assert dumped["kinds"] == ("call",)
    assert dumped["call_lines"] == (5,)


def test_mcp_graph_edges_say_what_made_them(tmp_path: Path):
    root = _project(tmp_path)
    payload = run_graph(
        root, response_format="full", top_n=10, internal_only=True, max_nodes=100
    ).model_dump()
    edges = {(e["source"], e["target"]): e for e in payload["edges"]}
    call = edges[("pkg.x", "pkg.sub")]
    assert (call["kinds"], call["call_lines"]) == (("call",), (5,))
    assert call["lines"] == ()
    imported = edges[("pkg.sub", "pkg.x")]
    assert imported["kinds"] == ("import",)
    assert imported["call_lines"] == ()
    assert imported["type_checking_only"] is False


def test_graph_header_does_not_count_a_call_edge_as_an_import(tmp_path: Path):
    root = _project(tmp_path)
    header = CliRunner().invoke(main, ["graph", str(root)]).output.splitlines()[0]
    assert header == "# 3 internal module(s), 3 import edge(s), 1 call-only edge(s)"


def test_graph_header_is_unchanged_when_no_call_makes_an_edge(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text("import pkg.b\n", encoding="utf-8")
    (tmp_path / "pkg" / "b.py").write_text("X = 1\n", encoding="utf-8")
    header = CliRunner().invoke(main, ["graph", str(tmp_path)]).output.splitlines()[0]
    assert "call-only" not in header
