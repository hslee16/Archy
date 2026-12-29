"""Greedy modularity communities, the partition `networkx` finds, sooner (#2104).

`nx.community.greedy_modularity_communities` keeps one priority queue per
community and another of each queue's best entry. The merge it takes is the
smallest `(-dq, u, v)` over every connected pair, so one `heapq` of all pairs
picks the same one. The pair is symmetric and `(u, v)` sorts before `(v, u)`, so
only `u < v` is queued, and nodes must therefore be orderable. An entry is
current only while the pair still has that `dq`.

The arithmetic, the order of the communities and the point where merging stops
follow `networkx`, so the partition is the same one, not an approximation.

archy:owns        greedy_communities
archy:mirrored-by greedy_communities -> archy.dsm_grouping, archy.score
"""

from __future__ import annotations

from collections import defaultdict
from heapq import heapify, heappop, heappush

import networkx as nx

Pairs = dict[object, dict[object, float]]  # keyed by nodes, which must be orderable


def _shares(graph: nx.Graph, weight: str | None) -> tuple[float, dict, dict]:
    """One edge's share of the total, and each node's out and in degree share."""
    q0 = 1 / graph.size(weight)
    if isinstance(graph, nx.DiGraph):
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


class _Merging:
    """The `dq` of merging each connected pair of communities, and their degree shares."""

    def __init__(self, graph: nx.Graph, weight: str | None) -> None:
        q0, self.a, self.b = _shares(graph, weight)
        self.pairs = _edge_counts(graph, weight)
        for u, row in self.pairs.items():
            for v, count in row.items():
                row[v] = q0 * count - self._expected(u, v)

    def _expected(self, u, v) -> float:
        a, b = self.a, self.b
        return a[u] * b[v] + b[u] * a[v]

    def queue(self) -> list[tuple]:
        queue = [
            (-dq, u, v)
            for u, row in self.pairs.items()
            for v, dq in row.items()
            if u < v  # ty: ignore[unsupported-operator]  (orderable, see the module docstring)
        ]
        heapify(queue)
        return queue

    def pop_best(self, queue: list[tuple]) -> tuple | None:
        while queue:
            negdq, u, v = heappop(queue)
            if u in self.pairs and self.pairs[u].get(v) == -negdq:
                return -negdq, u, v
        return None

    def merge(self, u, v, queue: list[tuple]) -> None:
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

    def _drop(self, u, v) -> None:
        for w in self.pairs[u]:
            del self.pairs[w][u]
        del self.pairs[u]
        self.a[v] += self.a[u]
        self.a[u] = 0
        if self.b is not self.a:
            self.b[v] += self.b[u]
            self.b[u] = 0


def greedy_communities(graph: nx.Graph, weight: str | None = None) -> list[frozenset]:
    """Merge the pair that gains most modularity until no merge gains any; largest first."""
    communities: dict[object, frozenset] = {node: frozenset([node]) for node in graph}
    if graph.size():
        merging = _Merging(graph, weight)
        queue = merging.queue()
        limit = 2 * len(queue) + 16
        while (best := merging.pop_best(queue)) and best[0] >= 0:
            _, u, v = best
            merging.merge(u, v, queue)
            communities[v] |= communities.pop(u)
            if len(queue) > limit:
                queue = merging.queue()
    found: list[frozenset] = list(communities.values())
    found.sort(key=len, reverse=True)
    return found
