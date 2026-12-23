"""Hand-written graph definitions and generators for the Hegel analysis properties.

The oracles here deliberately call no `networkx` algorithm and nothing from
`archy`, so a property comparing against them does not compare the code under
test with itself. Edges are a set of `(importer, imported)` pairs.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

import hegel
import hegel.generators as gs

Edges = set[tuple[str, str]]


@hegel.composite
def sparse_digraphs(
    tc: hegel.TestCase,
    *,
    min_nodes: int = 1,
    max_nodes: int = 6,
    self_loops: bool = True,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Like `digraphs`, but the edge count is drawn too, so sparse shapes occur."""
    n = tc.draw(gs.integers(min_nodes, max_nodes))
    nodes = [f"m{i}" for i in range(n)]
    pairs = [(u, v) for u in nodes for v in nodes if self_loops or u != v]
    if not pairs:
        return nodes, []
    return nodes, tc.draw(gs.lists(gs.sampled_from(pairs), unique=True, max_size=2 * n + 2))


def reach(nodes: Iterable[str], edges: Edges) -> dict[str, set[str]]:
    """For each node, what a path of one or more edges leads to."""
    return {start: _reached_from(start, edges) for start in nodes}


def _reached_from(start: str, edges: Edges) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        here = stack.pop()
        found = {v for u, v in edges if u == here} - seen
        seen |= found
        stack.extend(found)
    return seen


def distances_to(targets: set[str], edges: Edges) -> dict[str, int]:
    """Fewest edges from each node to any of `targets` (targets themselves are 0)."""
    found = dict.fromkeys(targets, 0)
    frontier = set(targets)
    hop = 0
    while frontier:
        hop += 1
        frontier = {u for u, v in edges if v in frontier and u not in found}
        found.update(dict.fromkeys(frontier, hop))
    return found


def components(nodes: Iterable[str], edges: Edges) -> list[frozenset[str]]:
    """Strongly connected components: the classes of mutual reachability."""
    nodes = list(nodes)
    closure = reach(nodes, edges)
    found = {_component(n, closure) for n in nodes}
    return sorted(found, key=sorted)


def _component(node: str, closure: dict[str, set[str]]) -> frozenset[str]:
    return frozenset({node} | {m for m in closure[node] if node in closure.get(m, set())})


def cyclic_components(nodes: Iterable[str], edges: Edges) -> list[frozenset[str]]:
    """Components holding an import cycle: two or more members, or a self-import."""
    return [c for c in components(nodes, edges) if _is_cyclic(c, edges)]


def _is_cyclic(component: frozenset[str], edges: Edges) -> bool:
    return len(component) > 1 or (min(component), min(component)) in edges


def longest_chain(nodes: Iterable[str], edges: Edges) -> int:
    """Edges on the longest path once every component is collapsed to one point."""
    groups = components(nodes, edges)
    of = {n: i for i, group in enumerate(groups) for n in group}
    collapsed = {(of[u], of[v]) for u, v in edges if of[u] != of[v]}

    def height(i: int) -> int:
        return max((1 + height(j) for k, j in collapsed if k == i), default=0)

    return max((height(i) for i in range(len(groups))), default=0)


def partitions(items: list[str]) -> Iterator[list[set[str]]]:
    if not items:
        yield []
        return
    head, *rest = items
    for part in partitions(rest):
        yield [{head}, *part]
        for i in range(len(part)):
            yield [*part[:i], part[i] | {head}, *part[i + 1 :]]


def directed_modularity(part: list[set[str]], weights: dict[tuple[str, str], int]) -> float:
    """Leicht-Newman Q: sum over blocks of L_c/m - (out_c * in_c)/m^2."""
    total = sum(weights.values())
    q = 0.0
    for block in part:
        inside = sum(w for (u, v), w in weights.items() if u in block and v in block)
        out = sum(w for (u, _), w in weights.items() if u in block)
        into = sum(w for (_, v), w in weights.items() if v in block)
        q += inside / total - out * into / total**2
    return q


def instability(nodes: Iterable[str], edges: Edges) -> dict[str, float]:
    """Martin's I = Ce / (Ce + Ca) over `nodes`, self-imports ignored, 0 when isolated."""
    nodes = set(nodes)
    out = {}
    for n in nodes:
        ce = len(_imported_by(n, edges) & nodes)
        ca = len(_importers_of(n, edges) & nodes)
        out[n] = ce / (ce + ca) if ce + ca else 0.0
    return out


def _imported_by(node: str, edges: Edges) -> set[str]:
    return {v for u, v in edges if u == node and v != node}


def _importers_of(node: str, edges: Edges) -> set[str]:
    return {u for u, v in edges if v == node and u != node}


def parent_edges(internal: Iterable[str]) -> Edges:
    """`a.b.c -> a.b` and `a.b.c -> a` for each parent that is itself a module."""
    internal = set(internal)
    return {(n, parent) for n in internal for parent in _packages_above(n) if parent in internal}


def _packages_above(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts))]
