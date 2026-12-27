"""Order the members of one SCC so that few edges point backwards inside it.

archy:owns        back_edge_order
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

import networkx as nx

_FAS_EXACT_LIMIT = 16


def back_edge_order(graph: nx.DiGraph, members: Iterable[str]) -> tuple[str, ...]:
    """Order one SCC to minimise edges pointing backwards inside it.

    Alphabetical order made `back_edge_count` depend on module names: the same
    3-cycle reports one back edge under one spelling and two under a rotation
    (#1598). Minimum feedback arc set is NP-hard, so small SCCs are solved
    exactly and larger ones use a deterministic source/sink peel.
    """
    nodes = tuple(sorted(members))
    if len(nodes) < 2:
        return nodes
    if len(nodes) <= _FAS_EXACT_LIMIT:
        return _minimum_back_edge_order(graph, nodes)
    return _greedy_back_edge_order(graph, nodes)


def _minimum_back_edge_order(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[str, ...]:
    """Exact minimum feedback arc order via subset DP, for a small SCC.

    `dp[mask]` is the fewest backward edges in any ordering of `mask`. Adding
    `v` after `mask` costs one edge per `v -> earlier` edge. The first vertex
    is then chosen from the completed table, so a tie resolves to the
    lexicographically smallest optimal order.
    """
    outgoing, incoming = _scc_bit_edges(graph, nodes)
    dp = _minimum_costs(outgoing)
    mask = (1 << len(nodes)) - 1
    order: list[str] = []
    while mask:
        vertex = _first_optimal_vertex(dp, incoming, mask)
        order.append(nodes[vertex])
        mask ^= 1 << vertex
    return tuple(order)


def _scc_bit_edges(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[list[int], list[int]]:
    """Each node's outgoing and incoming neighbours inside the SCC, as bit masks."""
    index = {name: i for i, name in enumerate(nodes)}
    outgoing = [0] * len(nodes)
    incoming = [0] * len(nodes)
    for source in nodes:
        source_i = index[source]
        for target in graph.successors(source):
            target_i = index.get(target)
            if target_i is None:
                continue
            outgoing[source_i] |= 1 << target_i
            incoming[target_i] |= 1 << source_i
    return outgoing, incoming


def _minimum_costs(outgoing: list[int]) -> list[int]:
    """`dp[mask]`: the fewest backward edges in any ordering of `mask`."""
    full = (1 << len(outgoing)) - 1
    unreachable = len(outgoing) * len(outgoing) + 1
    dp = [unreachable] * (full + 1)
    dp[0] = 0
    for mask in range(full + 1):
        base = dp[mask]
        if base == unreachable:
            continue
        _relax_supersets(mask, outgoing, dp)
    return dp


def _relax_supersets(mask: int, outgoing: list[int], dp: list[int]) -> None:
    """Relax every ordering that appends one more vertex to `mask`."""
    base = dp[mask]
    remaining = (len(dp) - 1) ^ mask
    while remaining:
        bit = remaining & -remaining
        vertex = bit.bit_length() - 1
        nxt = mask | bit
        cost = base + (outgoing[vertex] & mask).bit_count()
        if cost < dp[nxt]:
            dp[nxt] = cost
        remaining ^= bit


def _first_optimal_vertex(dp: list[int], incoming: list[int], mask: int) -> int:
    """The smallest-index vertex that can start an optimal ordering of `mask`."""
    remaining = mask
    while remaining:
        bit = remaining & -remaining
        vertex = bit.bit_length() - 1
        rest = mask ^ bit
        # `vertex` first contributes only the edges later vertices send to it.
        if dp[rest] + (incoming[vertex] & rest).bit_count() == dp[mask]:
            return vertex
        remaining ^= bit
    raise AssertionError("every reachable mask has an optimal first vertex")


@dataclass
class _Peel:
    """The vertices of an SCC not yet placed, with their degrees among themselves."""

    graph: nx.DiGraph
    remaining: set[str]
    outgoing: dict[str, int]
    incoming: dict[str, int]

    @classmethod
    def of(cls, graph: nx.DiGraph, nodes: tuple[str, ...]) -> _Peel:
        """In/out degrees counting only edges whose other endpoint is also in `nodes`."""
        remaining = set(nodes)
        outgoing = dict.fromkeys(remaining, 0)
        incoming = dict.fromkeys(remaining, 0)
        for source in remaining:
            for target in graph.successors(source):
                if target in remaining:
                    outgoing[source] += 1
                    incoming[target] += 1
        return cls(graph, remaining, outgoing, incoming)

    def choose(self) -> tuple[str, bool]:
        """The next vertex to peel, and whether it belongs at the front."""
        for degree, to_left in ((self.outgoing, False), (self.incoming, True)):
            zeroes = [name for name in self.remaining if degree[name] == 0]
            if zeroes:
                return min(zeroes), to_left
        # No source or sink: peel the vertex that leaves the most edges pointing
        # forward, breaking a tie by degree and then by name for stable output.
        vertex = min(
            self.remaining,
            key=lambda name: (
                -(self.outgoing[name] - self.incoming[name]),
                -self.outgoing[name],
                self.incoming[name],
                name,
            ),
        )
        return vertex, True

    def drop(self, vertex: str) -> None:
        """Remove `vertex` and decrement the degrees of its still-remaining neighbours."""
        self.remaining.remove(vertex)
        for pred in self.remaining.intersection(self.graph.predecessors(vertex)):
            self.outgoing[pred] -= 1
        for succ in self.remaining.intersection(self.graph.successors(vertex)):
            self.incoming[succ] -= 1


def _greedy_back_edge_order(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[str, ...]:
    """Source/sink peel for an SCC too large for the exact subset DP."""
    peel = _Peel.of(graph, nodes)
    left: list[str] = []
    right: deque[str] = deque()
    while peel.remaining:
        vertex, to_left = peel.choose()
        if to_left:
            left.append(vertex)
        else:
            right.appendleft(vertex)
        peel.drop(vertex)
    return tuple(left + list(right))
