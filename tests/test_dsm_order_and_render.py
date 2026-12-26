"""The greedy back-edge ordering and the ASCII block rules, hand-worked."""

from __future__ import annotations

import networkx as nx

from archy import dsm_fas
from archy.dsm import build_dsm, diff_dsm, render_ascii


def _g(*edges: tuple[str, str]) -> nx.DiGraph:
    g: nx.DiGraph = nx.DiGraph()
    for u, v in edges:
        g.add_edge(u, v, lines=(1,), call_count=0)
    return g


def test_greedy_order_peels_by_degrees_that_shrink_as_vertices_leave(monkeypatch):
    """Hand-worked on a-c, b-a, c-b, c-d, d-a, d-c (source depends on target).

    Out/in degrees are a 1/2, b 1/1, c 2/2, d 2/1. No source or sink, so d (the
    largest out minus in) goes to the front. That leaves a, b and c at 1/1, so the
    name picks a for the front. Then b has no outgoing edge and goes to the back,
    which leaves c with none either, so it goes just before b.
    """
    monkeypatch.setattr(dsm_fas, "_FAS_EXACT_LIMIT", 1)
    edges = [("a", "c"), ("b", "a"), ("c", "b"), ("c", "d"), ("d", "a"), ("d", "c")]
    graph = _g(*edges)

    assert dsm_fas.back_edge_order(graph, "abcd") == ("d", "a", "c", "b")


def test_dsm_cells_and_cycle_closing_additions_are_row_major():
    before = build_dsm(_g(), group_by="layer")
    after = build_dsm(_g(("b", "a"), ("a", "c"), ("c", "b")), group_by="layer")
    assert after.ordering == ("a", "b", "c")
    expected = [(0, 2), (1, 0), (2, 1)]
    assert [(c.row, c.col) for c in after.cells] == expected

    diff = diff_dsm(before, after)
    assert [(c.row, c.col) for c in diff.added] == expected
    assert [(c.row, c.col) for c in diff.new_back_edges] == expected
    assert [(e.source, e.target) for e in diff.cycle_closing_edges] == [
        ("a", "c"),
        ("b", "a"),
        ("c", "b"),
    ]


def test_render_ascii_rules_columns_and_separates_group_blocks():
    """a depends on b, so b is Layer-0 and a Layer-1 and each is its own block."""
    dsm = build_dsm(_g(("a", "b")), group_by="layer")

    assert render_ascii(dsm, label_width=4).splitlines()[-5:] == [
        "        1 | 2",
        "        --+--",
        "1 a    \\ | X",
        "",
        "2 b    . | \\",
    ]
