"""`greedy_communities` finds `networkx`'s partition, in its order (#2104)."""

from __future__ import annotations

import random

import networkx as nx
import pytest

from archy.communities import greedy_communities


def _random_graph(seed: int) -> nx.Graph:
    """Small graphs, where equal gains are common and the tie order decides.

    A third are weighted, half directed, some self-importing, and every fifth is
    named by strings in shuffled order, which tie differently from integers.
    """
    rng = random.Random(seed)
    graph = nx.gnp_random_graph(rng.randint(1, 40), rng.random() * 0.4, seed, seed % 2 == 0)
    if seed % 3 == 0:
        for u, v in graph.edges:
            graph[u][v]["w"] = rng.randint(1, 4)
    if seed % 7 == 0:
        graph.add_edge(0, 0)
    if seed % 5 == 0:
        names = [f"m{i}" for i in range(len(graph))]
        rng.shuffle(names)
        graph = nx.relabel_nodes(graph, dict(enumerate(names)))
    return graph


@pytest.mark.parametrize("seeds", [range(start, start + 300) for start in (0, 300)])
def test_every_partition_matches_networkx(seeds: range) -> None:
    merged = 0
    for seed in seeds:
        graph = _random_graph(seed)
        weight = "w" if seed % 3 == 0 else None
        expected = nx.community.greedy_modularity_communities(graph, weight=weight)
        found = greedy_communities(graph, weight=weight)
        assert [set(c) for c in found] == [set(c) for c in expected], seed
        merged += len(expected) < len(graph)
    # The fixtures have to reach merges, or two sets of singletons would agree.
    assert merged > 200


def test_a_graph_without_edges_is_all_singletons() -> None:
    graph = nx.DiGraph()
    graph.add_nodes_from("ba")
    assert greedy_communities(graph) == [frozenset("b"), frozenset("a")]
