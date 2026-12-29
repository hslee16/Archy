"""The faster greedy-modularity loop gives `networkx`'s partitions exactly (#2092)."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import networkx as nx
import pytest
from networkx.algorithms.community import modularity_max

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import fast_greedy  # ty: ignore[unresolved-import]  (added to sys.path above)


def _random_graph(seed: int) -> nx.Graph:
    """Small graphs, where equal gains are common and the tie order decides."""
    rng = random.Random(seed)
    graph = nx.gnp_random_graph(rng.randint(2, 40), rng.random() * 0.4, seed, seed % 2 == 0)
    if seed % 3 == 0:
        for u, v in graph.edges:
            graph[u][v]["w"] = rng.randint(1, 4)
    if seed % 7 == 0:
        graph.add_edge(0, 0)
    return graph


def test_every_partition_matches_networkx(monkeypatch: pytest.MonkeyPatch) -> None:
    graphs = {seed: _random_graph(seed) for seed in range(600)}
    weights = {seed: "w" if seed % 3 == 0 else None for seed in graphs}

    def partitions() -> list:
        return [
            nx.community.greedy_modularity_communities(graph, weight=weights[seed])
            for seed, graph in graphs.items()
            if graph.number_of_edges()
        ]

    expected = partitions()
    monkeypatch.setattr(
        modularity_max,
        "_greedy_modularity_communities_generator",
        fast_greedy.communities_generator,
    )
    assert partitions() == expected
    # The fixture has to reach merges, or two empty answers would agree.
    assert sum(len(found) > 1 for found in expected) > 100
