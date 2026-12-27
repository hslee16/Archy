"""`_call_stats` averages calls over the edges that carry any, not over all edges (#807)."""

from __future__ import annotations

import networkx as nx

from archy.score import _call_stats


def test_call_stats_skip_zero_call_edges_in_count_and_average():
    """a->b carries no calls, a->c carries 2, b->c carries 3: two edges carry calls, 2 + 3 = 5
    calls, and 5 / 2 = 2.5. Counting the zero-call edge would give (3, 5, 5/3)."""
    g = nx.DiGraph()
    g.add_edge("a", "b", call_count=0)
    g.add_edge("a", "c", call_count=2)
    g.add_edge("b", "c", call_count=3)
    assert any(d["call_count"] == 0 for _, _, d in g.edges(data=True))  # the fixture reaches it
    assert _call_stats(g) == (2, 5, 2.5)


def test_call_stats_of_a_graph_with_no_calls_are_zero_not_a_division_error():
    g = nx.DiGraph()
    g.add_edge("a", "b")  # an import edge with no call_count at all
    g.add_edge("b", "c", call_count=0)
    assert _call_stats(g) == (0, 0, 0.0)
