"""Cycle detection against brute-force reachability.

The reference is written from the definition: a cycle is a set of two or more
modules (`min_size`) that all reach each other, or one module importing itself.
It can fail at import time when the edges that are not deferred still hold a
cycle among those modules.
"""

from __future__ import annotations

from collections import Counter
from itertools import product

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.cycles import scan_cycles
from tests.hegel_support import digraphs, hegel_test, to_digraph

Edge = tuple[str, str]


def reachable(edges: list[Edge], start: str) -> set[str]:
    """Everything one or more edges away from `start`."""
    seen: set[str] = set()
    frontier = [start]
    while frontier:
        node = frontier.pop()
        for source, target in edges:
            if source == node and target not in seen:
                seen.add(target)
                frontier.append(target)
    return seen


def is_cycle(modules: tuple[str, ...], flags: dict, min_size: int) -> bool:
    if len(modules) == 1:
        return (modules[0], modules[0]) in flags
    return len(modules) >= min_size


def row(modules: tuple[str, ...], flags: dict[Edge, dict[str, bool]]) -> tuple:
    """What a scan should report for the cycle among `modules`."""
    inside = sorted(e for e in flags if e[0] in modules and e[1] in modules)
    eager = [e for e in inside if not (flags[e]["deferred"] or flags[e]["type_checking_only"])]
    import_time = any(n in reachable(eager, n) for n in modules)
    return (
        modules,
        tuple((e, flags[e]["deferred"]) for e in inside),
        sum(flags[e]["type_checking_only"] for e in inside),
        sum(flags[e]["deferred"] for e in inside),
        import_time,
    )


def reference(nodes: list[str], flags: dict[Edge, dict[str, bool]], min_size: int) -> list[tuple]:
    edges = list(flags)
    reach = {n: reachable(edges, n) for n in nodes}
    components = {frozenset({n} | {m for m in reach[n] if n in reach[m]}) for n in nodes}
    members = (tuple(sorted(component)) for component in components)
    out = [row(modules, flags) for modules in members if is_cycle(modules, flags, min_size)]
    out.sort(key=lambda c: (not c[4], -len(c[0]), c[0][0]))
    return out


def observed(cycles) -> list[tuple]:
    return [
        (
            c.modules,
            tuple(((e.source, e.target), e.deferred) for e in c.edges),
            c.type_checking_edges,
            c.deferred_edges,
            c.import_time,
        )
        for c in cycles
    ]


def draw_flags(tc: hegel.TestCase, edges: list[Edge]) -> dict[Edge, dict[str, bool]]:
    return {
        edge: {
            "deferred": tc.draw(gs.booleans()),
            "type_checking_only": tc.draw(gs.booleans()),
        }
        for edge in edges
    }


def outranks(a: tuple, b: tuple) -> bool:
    """`a` can fail at import time and is listed above the larger `b`, which cannot."""
    return a[4] and not b[4] and len(a[0]) < len(b[0])


def note_shapes(shapes: Counter[str], full: list[tuple]) -> None:
    shapes["none"] += not full
    shapes["several"] += len(full) > 1
    shapes["self_loop_only"] += any(len(c[0]) == 1 for c in full)
    shapes["big"] += any(len(c[0]) > 3 for c in full)
    shapes["not_import_time"] += any(not c[4] for c in full)
    shapes["import_time_outranks_size"] += any(outranks(a, b) for a, b in product(full, full))


def flagged_graph(nodes: list[str], flags: dict[Edge, dict[str, bool]]):
    graph = to_digraph(nodes, list(flags))
    for (source, target), data in flags.items():
        graph[source][target].update(data)
    return graph


def without_type_checking(flags: dict, exclude: bool) -> dict:
    return {e: f for e, f in flags.items() if not (exclude and f["type_checking_only"])}


def check_cycles(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    nodes, edges = tc.draw(digraphs(max_nodes=6, self_loops=True))
    flags = draw_flags(tc, edges)
    graph = flagged_graph(nodes, flags)
    min_size = tc.draw(gs.integers(2, 3))
    exclude = tc.draw(gs.booleans())

    full = reference(nodes, flags, min_size)
    expected = reference(nodes, without_type_checking(flags, exclude), min_size)
    scan = scan_cycles(graph, min_size=min_size, exclude_type_checking=exclude)
    assert observed(scan.cycles) == expected
    assert scan.excluded_type_checking_edges == (sum(c[2] for c in full) if exclude else 0)

    note_shapes(shapes, full)
    shapes["exclusion_changes_answer"] += exclude and full != expected
    shapes["pair_under_min_size"] += has_hidden_pair(edges, min_size, full)


def has_hidden_pair(edges: list[Edge], min_size: int, full: list[tuple]) -> bool:
    """Two modules import each other, and `min_size` keeps that from being reported."""
    if min_size != 3 or full:
        return False
    return any(is_mutual(a, b, edges) for a, b in edges)


def is_mutual(a: str, b: str, edges: list[Edge]) -> bool:
    return a < b and (b, a) in edges


def test_cycles_match_brute_force() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        check_cycles(tc, shapes)

    run()
    wanted = ["none", "several", "self_loop_only", "big", "not_import_time"]
    wanted += ["import_time_outranks_size", "exclusion_changes_answer", "pair_under_min_size"]
    assert all(shapes[k] for k in wanted), shapes
