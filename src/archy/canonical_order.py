"""Number a graph's nodes by their edges, so module names rarely decide the order (#1592).

`greedy_modularity_communities` breaks ties by node order, so an order taken
from module names lets a rename move the score. Cells of nodes are split by
their edges into other cells until no split is left; where nodes still tie, one
is set apart (or all of them at once, when they are twins) and the splitting
resumes. A rename cannot change the result when
every tie left is between interchangeable nodes. Other ties (two disjoint cycles
of different lengths, say) are still broken by name: closing that needs a full
canonical labeling, which costs far more than such shapes in an import graph
are worth.

archy:owns        renumbered
"""

from __future__ import annotations

import heapq

import networkx as nx


class _Partition:
    """Ordered cells; a cell's color is the position it starts at.

    A split moves members to the top of their cell and leaves the rest where
    they are, so each costs what it moves and not the size of the cell.
    """

    def __init__(self, graph: nx.DiGraph, weight: str | None) -> None:
        self.succ = {v: _weights(graph.succ[v], weight) for v in graph}
        self.pred = {v: _weights(graph.pred[v], weight) for v in graph}
        # Dicts as ordered sets: removal is constant time and order is stable.
        self.cells = {0: dict.fromkeys(sorted(graph, key=str))}
        self.color = dict.fromkeys(graph, 0)
        self.queue = [0]
        self.queued = {0}

    def _move_to_top(self, start: int, groups: list[list]) -> None:
        """Take `groups` out of the cell at `start` into cells of their own above it."""
        members = self.cells[start]
        position = start + len(members)
        for group in reversed(groups):
            position -= len(group)
            for v in group:
                del members[v]
                self.color[v] = position
            self.cells[position] = dict.fromkeys(group)
            if position not in self.queued:
                self.queued.add(position)
                heapq.heappush(self.queue, position)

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
            touched: dict = {}
            for v, key in keys.items():
                touched.setdefault(self.color[v], {}).setdefault(key, []).append(v)
            for cell in sorted(touched):
                self._split_cell(cell, touched[cell])

    def _split_cell(self, cell: int, by_key: dict) -> None:
        groups = [by_key[key] for key in sorted(by_key)]
        if sum(map(len, groups)) == len(self.cells[cell]):
            # Every member was touched: the first group is the one that stays.
            groups = groups[1:]
        self._move_to_top(cell, groups)

    def _are_twins(self, members: dict) -> bool:
        """Same edges to the same nodes, so any order numbers the same graph."""
        last = next(reversed(members))
        return all(
            self.succ[v] == self.succ[last] and self.pred[v] == self.pred[last] for v in members
        )

    def break_tie(self, start: int) -> None:
        """Split a cell refinement could not separate: twins all at once, else one member."""
        members = self.cells[start]
        if self._are_twins(members):
            self._move_to_top(start, [[v] for v in list(members)[1:]])
        else:
            self._move_to_top(start, [[next(reversed(members))]])


def _weights(neighbours, weight: str | None) -> dict:
    return {v: data.get(weight, 1) if weight else 1 for v, data in neighbours.items()}


def renumbered(graph: nx.DiGraph, weight: str | None = None) -> nx.DiGraph:
    """`graph` with nodes 0..n-1, ordered by their edges (limits in the module docstring).

    Only the edges and, when `weight` names one, that edge attribute survive.
    """
    partition = _Partition(graph, weight)
    # Read once: a filtered view, which the score passes, counts its nodes on every `len`.
    size = len(graph)
    start = 0
    while start < size:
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
