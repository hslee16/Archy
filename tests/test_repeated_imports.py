"""A repeated import grows one edge in place, not by copying it (#1949)."""

from pathlib import Path

import networkx as nx

from archy.graph import build_graph
from archy.graph_assemble import _add_or_extend_edge, _seal_edges
from archy.parse_models import ImportRef


def _ref(line: int) -> ImportRef:
    return ImportRef(module="b", line=line, is_relative=False, imported_names=())


def test_a_repeat_appends_to_what_the_edge_already_holds():
    graph = nx.DiGraph()
    graph.add_nodes_from("ab")
    _add_or_extend_edge(graph, ("a", "b"), _ref(1), ("x",))
    _add_or_extend_edge(graph, ("a", "b"), _ref(2), ("y",))
    lines, names = graph["a"]["b"]["lines"], graph["a"]["b"]["names"]

    for line in range(3, 50):
        _add_or_extend_edge(graph, ("a", "b"), _ref(line), (f"n{line}",))

    # The same objects throughout: nothing was rebuilt per statement.
    assert graph["a"]["b"]["lines"] is lines
    assert graph["a"]["b"]["names"] is names
    _seal_edges(graph)
    assert graph["a"]["b"]["lines"] == tuple(range(1, 50))
    assert graph["a"]["b"]["names"] == tuple(sorted({"x", "y", *(f"n{i}" for i in range(3, 50))}))


def test_a_built_graph_carries_tuples(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "b.py").write_text("y = x = 1\n")
    (tmp_path / "pkg" / "a.py").write_text(
        "from pkg.b import y\nfrom pkg.b import x\nfrom pkg.b import y\n"
        "import os\nimport os\nfrom os import sep\nfrom os import altsep\n"
    )

    graph = build_graph(tmp_path)

    assert graph["pkg.a"]["pkg.b"]["lines"] == (1, 2, 3)
    assert graph["pkg.a"]["pkg.b"]["names"] == ("x", "y")
    assert graph["pkg.a"]["os"]["lines"] == (4, 5, 6, 7)
