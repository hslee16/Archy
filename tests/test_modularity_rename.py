"""Renaming modules must not move the modularity axis (#1592)."""

from __future__ import annotations

import random

import networkx as nx
import pytest

from archy.canonical_order import renumbered
from archy.score import compute_modularity, compute_modularity_weighted

# The ticket's graph: 0.167 under these names and 0.000 under the bijection, when
# the node order follows the names.
_EDGES = [(2, 7), (3, 4), (4, 7), (5, 4), (6, 4), (6, 7)]
_BIJECTION = [1, 3, 6, 5, 2, 7, 0, 4]


def _named(n: int, edges, names, calls=None) -> nx.DiGraph:
    """A graph inserted in name order, as a scan of a real tree inserts it."""
    graph = nx.DiGraph()
    graph.add_nodes_from(sorted(f"m{names[v]:03}" for v in range(n)))
    for a, b in sorted(edges, key=lambda e: (names[e[0]], names[e[1]])):
        count = calls[a, b] if calls else 0
        graph.add_edge(f"m{names[a]:03}", f"m{names[b]:03}", call_count=count)
    return graph


def _greedy_q(graph: nx.DiGraph) -> float:
    return nx.community.modularity(graph, nx.community.greedy_modularity_communities(graph))


def test_the_ticket_graph_scores_the_same_under_its_renaming():
    plain = _named(8, _EDGES, list(range(8)))
    renamed = _named(8, _EDGES, _BIJECTION)
    # The fixture still shows the defect in the library call it wraps.
    assert _greedy_q(plain) != pytest.approx(_greedy_q(renamed))
    assert compute_modularity(plain) == pytest.approx(compute_modularity(renamed), abs=1e-9)


@pytest.mark.parametrize("score", [compute_modularity, compute_modularity_weighted])
def test_random_graphs_score_the_same_under_random_renaming(score):
    rng = random.Random(1592)
    moved_without_the_order = 0
    for seed in range(400):
        n = rng.randint(4, 12)
        edges = list(nx.gnp_random_graph(n, rng.uniform(0.1, 0.5), seed, directed=True).edges())
        calls = {edge: rng.choice([0, 1, 5]) for edge in edges}
        names = list(range(n))
        rng.shuffle(names)
        plain = _named(n, edges, list(range(n)), calls)
        renamed = _named(n, edges, names, calls)
        assert score(plain) == pytest.approx(score(renamed), abs=1e-9), seed
        if edges:
            moved_without_the_order += abs(_greedy_q(plain) - _greedy_q(renamed)) > 1e-9
    assert moved_without_the_order > 0


@pytest.mark.parametrize(
    "edges",
    [
        # Twins: five importers of one module.
        [(i, 5) for i in range(5)],
        # Interchangeable but not twins: four chains under one hub.
        [edge for i in range(4) for edge in ((0, 1 + 2 * i), (1 + 2 * i, 2 + 2 * i))],
        # A ring, where refinement alone separates nothing.
        [(i, (i + 1) % 7) for i in range(7)],
    ],
    ids=["twins", "chains", "ring"],
)
def test_symmetric_graphs_number_the_same_under_any_naming(edges):
    n = max(max(edge) for edge in edges) + 1
    rng = random.Random(7)
    expected = sorted(renumbered(_named(n, edges, list(range(n)))).edges())
    for _ in range(20):
        names = list(range(n))
        rng.shuffle(names)
        assert sorted(renumbered(_named(n, edges, names)).edges()) == expected
