"""Number a graph's nodes by their edges, so module names rarely decide the order (#1592).

`greedy_modularity_communities` breaks ties by node order, so an order taken
from module names lets a rename move the score. Cells of nodes are split by
their edges into other cells until no split is left; where nodes still tie, one
is set apart and the splitting resumes. A rename cannot change the result when
every tie left is between interchangeable nodes. Other ties (two disjoint cycles
of different lengths, say) are still broken by name: closing that needs a full
canonical labeling, which costs far more than such shapes in an import graph
are worth.
"""

from __future__ import annotations

import heapq

import networkx as nx


class _Partition:
    """Ordered cells; a cell's color is the position it starts at."""

    def __init__(self, graph: nx.DiGraph, weight: str | None) -> None:
        self.succ = {v: _weights(graph.succ[v], weight) for v in graph}
        self.pred = {v: _weights(graph.pred[v], weight) for v in graph}
        self.cells = {0: sorted(graph, key=str)}
        self.color = dict.fromkeys(graph, 0)
        self.queue = [0]
        self.queued = {0}

    def _push(self, start: int) -> None:
        if start not in self.queued:
            self.queued.add(start)
            heapq.heappush(self.queue, start)

    def _split(self, start: int, groups: list[list]) -> None:
        for group in groups:
            self.cells[start] = group
            for v in group:
                self.color[v] = start
            self._push(start)
            start += len(group)

    def _edges_into(self, splitter: list) -> dict:
        """Per neighbour of the splitter: its edge weights into and out of it."""
        hit: dict = {}
        for member in splitter:
            for side, neighbours in enumerate((self.pred[member], self.succ[member])):
                for v, w in neighbours.items():
                    hit.setdefault(v, ([], []))[side].append(w)
        return {v: (tuple(sorted(out)), tuple(sorted(into))) for v, (out, into) in hit.items()}

    def refine(self) -> None:
        while self.queue:
            start = heapq.heappop(self.queue)
            self.queued.discard(start)
            keys = self._edges_into(list(self.cells[start]))
            for cell in sorted({self.color[v] for v in keys}):
                groups: dict = {}
                for v in self.cells[cell]:
                    groups.setdefault(keys.get(v, ((), ())), []).append(v)
                if len(groups) > 1:
                    self._split(cell, [groups[key] for key in sorted(groups)])

    def break_tie(self, start: int) -> None:
        """Set apart the members of a cell that refinement could not separate."""
        members = self.cells[start]
        first = members[0]
        if all(
            self.succ[v] == self.succ[first] and self.pred[v] == self.pred[first] for v in members
        ):
            # Twins: any order numbers the same graph, so take them all at once.
            self._split(start, [[v] for v in members])
        else:
            self._split(start, [[first], members[1:]])


def _weights(neighbours, weight: str | None) -> dict:
    return {v: data.get(weight, 1) if weight else 1 for v, data in neighbours.items()}


def renumbered(graph: nx.DiGraph, weight: str | None = None) -> nx.DiGraph:
    """`graph` with nodes 0..n-1, ordered by their edges (limits in the module docstring).

    Only the edges and, when `weight` names one, that edge attribute survive.
    """
    partition = _Partition(graph, weight)
    start = 0
    while start < len(graph):
        partition.refine()
        if len(partition.cells[start]) > 1:
            partition.break_tie(start)
        else:
            start += 1
    number = partition.color
    out = nx.DiGraph()
    out.add_nodes_from(range(len(graph)))
    edges = sorted(
        (number[a], number[b], data.get(weight, 1) if weight else 1)
        for a, b, data in graph.edges(data=True)
    )
    out.add_weighted_edges_from(edges, weight=weight or "weight")
    return out
