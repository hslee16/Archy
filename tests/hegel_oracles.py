"""Brute-force graph facts for the Hegel tests. No networkx, so no shared code with archy.

Exponential, and meant for graphs of a handful of nodes.
"""

from __future__ import annotations

from collections.abc import Iterable

Edge = tuple[str, str]
Step = tuple[str, ...]


def successors(nodes: Iterable[str], edges: Iterable[Edge]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {n: set() for n in nodes}
    for source, target in edges:
        out[source].add(target)
    return out


def reachable(out: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        for node in out[stack.pop()]:
            if node not in seen:
                seen.add(node)
                stack.append(node)
    return seen


def groups(nodes: list[str], edges: list[Edge]) -> dict[str, Step]:
    """Each node's strongly connected component, by mutual reachability."""
    out = successors(nodes, edges)
    reach = {n: reachable(out, n) | {n} for n in nodes}
    return {n: tuple(sorted(m for m in reach[n] if n in reach[m])) for n in nodes}


def in_cycles(nodes: list[str], edges: list[Edge]) -> set[str]:
    """Nodes that can reach themselves over one or more imports, self-imports included."""
    out = successors(nodes, edges)
    return {n for n in nodes if n in reachable(out, n)}


def longest_chains(nodes: list[str], edges: list[Edge]) -> list[tuple[Step, ...]]:
    """Every longest path through the cycle groups, as sequences of groups."""
    group = groups(nodes, edges)
    out: dict[Step, set[Step]] = {step: set() for step in group.values()}
    for source, target in edges:
        if group[source] != group[target]:
            out[group[source]].add(group[target])
    paths: list[tuple[Step, ...]] = []

    def walk(path: tuple[Step, ...]) -> None:
        paths.append(path)
        for following in out[path[-1]]:
            walk((*path, following))

    for start in set(group.values()):
        walk((start,))
    longest = max(len(p) for p in paths)
    return [p for p in paths if len(p) == longest]


def depth(nodes: list[str], edges: list[Edge]) -> int:
    """Links on the longest import chain."""
    return len(longest_chains(nodes, edges)[0]) - 1


def longest_through(nodes: list[str], edges: list[Edge], edge: Edge) -> int | None:
    """Links on the longest chain using `edge`, or None when it sits inside a cycle group."""
    group = groups(nodes, edges)
    if group[edge[0]] == group[edge[1]]:
        return None
    backward = successors(nodes, [(b, a) for a, b in edges])
    forward = successors(nodes, edges)
    return _longest_from(backward, group, edge[0]) + 1 + _longest_from(forward, group, edge[1])


def _longest_from(out: dict[str, set[str]], group: dict[str, Step], start: str) -> int:
    """Links on the longest path from `start`'s cycle group, one per group entered."""
    best = 0

    def walk_group(entry: str, seen: set[Step], length: int) -> None:
        for member in group[entry]:
            walk(member, seen, length)

    def walk(node: str, seen: set[Step], length: int) -> None:
        nonlocal best
        best = max(best, length)
        for following in out[node]:
            # `seen` holds `node`'s own group, so steps inside it are skipped too.
            if group[following] not in seen:
                walk_group(following, seen | {group[following]}, length + 1)

    walk_group(start, {group[start]}, 0)
    return best
