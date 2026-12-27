"""Narrow an import graph to the modules a DSM was asked to show.

archy:owns        DsmScope, narrow_to_scope
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import networkx as nx


@dataclass(frozen=True)
class DsmScope:
    """The part of the graph a DSM was asked for."""

    package: str | None = None
    focus: str | None = None
    focus_depth: int = 1


def _did_you_mean(
    suggest: Callable[[Iterable[str], str], list[str]] | None, known: Iterable[str], ref: str
) -> str:
    near = suggest(known, ref) if suggest is not None else []
    return f"; did you mean {', '.join(near)}?" if near else ""


def narrow_to_scope(
    graph: nx.DiGraph,
    scope: DsmScope,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    """The internal subgraph, then `package`, then `focus`.

    Raises `ValueError` for a name that matches nothing.
    """
    sub = _internal_subgraph(graph)
    package, focus = scope.package, scope.focus
    if package is not None:
        sub = _narrow_to_package(sub, package, suggest)
    if focus is not None:
        within = f" within package {package!r}" if package is not None else ""
        sub = _narrow_to_focus(sub, (focus, scope.focus_depth), within, suggest)
    return sub


def _narrow_to_package(
    sub: nx.DiGraph,
    package: str,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    narrowed = _filter_by_package(sub, package)
    if not narrowed:
        # The filter matches on dot boundaries, so a trailing dot is not a near miss.
        hint = _did_you_mean(suggest, sub, package.rstrip("."))
        raise ValueError(f"package {package!r} matches no internal module{hint}")
    return narrowed


def _narrow_to_focus(
    sub: nx.DiGraph,
    focus_spec: tuple[str, int],
    within: str,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    focus, depth = focus_spec
    if focus not in sub:
        hint = _did_you_mean(suggest, sub, focus)
        raise ValueError(f"focus {focus!r} is not an internal module{within}{hint}")
    return _filter_by_focus(sub, focus, depth)


def _ordered_subgraph(graph: nx.DiGraph, keep: set[str]) -> nx.DiGraph:
    # Graph.subgraph may iterate a small filter set in hash order. A predicate
    # keeps the parent graph's order, which breaks ties in topological_sort.
    return nx.subgraph_view(graph, filter_node=keep.__contains__).copy()


def _internal_subgraph(graph: nx.DiGraph) -> nx.DiGraph:
    internal = {n for n, d in graph.nodes(data=True) if not d.get("external")}
    return _ordered_subgraph(graph, internal)


def _filter_by_package(graph: nx.DiGraph, prefix: str) -> nx.DiGraph:
    keep = {n for n in graph.nodes() if n == prefix or n.startswith(prefix + ".")}
    return _ordered_subgraph(graph, keep)


def _filter_by_focus(graph: nx.DiGraph, focus: str, depth: int) -> nx.DiGraph:
    keep: set[str] = {focus}
    frontier: set[str] = {focus}
    for _ in range(max(depth, 0)):
        next_frontier: set[str] = set()
        for n in frontier:
            next_frontier.update(graph.successors(n))
            next_frontier.update(graph.predecessors(n))
        next_frontier -= keep
        keep.update(next_frontier)
        frontier = next_frontier
        if not frontier:
            break
    return _ordered_subgraph(graph, keep)
