"""A faster stand-in for `networkx`'s greedy modularity merge loop.

`networkx` keeps one priority queue per community and another of each queue's
best entry. The merge it takes is the smallest `(-dq, u, v)` over every
connected pair, so one `heapq` of all pairs picks the same one. The pair is
symmetric and `(u, v)` sorts before `(v, u)`, so only `u < v` is queued. An
entry is current only while the pair still has that `dq`.

The arithmetic, the order of the communities and the wrapper that decides when
to stop are `networkx`'s own, so the partition is identical, not approximate.

archy:owns        communities_generator, install
"""

from __future__ import annotations

from collections import defaultdict
from heapq import heapify, heappop, heappush

import networkx as nx
from networkx.algorithms.community import modularity_max

Pairs = dict[int, dict[int, float]]


def _shares(graph: nx.Graph, weight: str | None) -> tuple[float, dict, dict]:
    """One edge's share of the total, and each node's out and in degree share."""
    q0 = 1 / graph.size(weight)
    if graph.is_directed():
        out = {node: degree * q0 for node, degree in graph.out_degree(weight=weight)}
        return q0, out, {node: degree * q0 for node, degree in graph.in_degree(weight=weight)}
    half = {node: degree * q0 * 0.5 for node, degree in graph.degree(weight=weight)}
    return q0, half, half


def _edge_counts(graph: nx.Graph, weight: str | None) -> Pairs:
    """Edges, or their weight, between each pair of distinct nodes in either direction."""
    counts: Pairs = defaultdict(lambda: defaultdict(float))
    for u, v, count in graph.edges(data=weight, default=1):
        if u != v:
            counts[u][v] += count
            counts[v][u] += count
    return counts


class _Communities:
    """The `dq` of merging each connected pair of communities, and their degree shares."""

    def __init__(self, graph: nx.Graph, weight: str | None, resolution: float) -> None:
        q0, self.a, self.b = _shares(graph, weight)
        self.resolution = resolution
        self.pairs = _edge_counts(graph, weight)
        for u, row in self.pairs.items():
            for v, count in row.items():
                row[v] = q0 * count - self._expected(u, v)

    def _expected(self, u: int, v: int) -> float:
        a, b = self.a, self.b
        return self.resolution * (a[u] * b[v] + b[u] * a[v])

    def queue(self) -> list[tuple]:
        queue = [(-dq, u, v) for u, row in self.pairs.items() for v, dq in row.items() if u < v]
        heapify(queue)
        return queue

    def pop_best(self, queue: list[tuple]) -> tuple | None:
        while queue:
            negdq, u, v = heappop(queue)
            if u in self.pairs and self.pairs[u].get(v) == -negdq:
                return -negdq, u, v
        return None

    def merge(self, u: int, v: int, queue: list[tuple]) -> None:
        """Fold community `u` into `v`, queueing every pair whose `dq` changed."""
        pairs = self.pairs
        u_nbrs, v_nbrs = set(pairs[u]), set(pairs[v])
        both = u_nbrs & v_nbrs
        for w in (u_nbrs | v_nbrs) - {u, v}:
            if w in both:
                dq = pairs[v][w] + pairs[u][w]
            elif w in v_nbrs:
                dq = pairs[v][w] - self._expected(u, w)
            else:
                dq = pairs[u][w] - self._expected(v, w)
            pairs[v][w] = pairs[w][v] = dq
            heappush(queue, (-dq, v, w) if v < w else (-dq, w, v))
        self._drop(u, v)

    def _drop(self, u: int, v: int) -> None:
        for w in self.pairs[u]:
            del self.pairs[w][u]
        del self.pairs[u]
        self.a[v] += self.a[u]
        self.a[u] = 0
        if self.b is not self.a:
            self.b[v] += self.b[u]
            self.b[u] = 0


def communities_generator(graph: nx.Graph, weight: str | None = None, resolution: float = 1):
    """Yield what `_greedy_modularity_communities_generator` yields, in its order."""
    merging = _Communities(graph, weight, resolution)
    communities = {node: frozenset([node]) for node in graph}
    yield communities.values()
    queue = merging.queue()
    limit = 2 * len(queue) + 16
    while best := merging.pop_best(queue):
        dq, u, v = best
        yield dq
        merging.merge(u, v, queue)
        communities[v] = frozenset(communities[u] | communities[v])
        del communities[u]
        if len(queue) > limit:
            queue = merging.queue()
        yield communities.values()


def install() -> None:
    """Make `networkx`'s greedy modularity use this loop in this process."""
    modularity_max._greedy_modularity_communities_generator = communities_generator
