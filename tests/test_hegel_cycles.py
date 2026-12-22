"""Cycle detection against brute-force reachability.

The reference is written from the definition: a cycle is a set of two or more
modules (`min_size`) that all reach each other, or one module importing itself.
It can fail at import time when the edges that are not deferred still hold a
cycle among those modules.
"""

from __future__ import annotations

from collections import Counter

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


def reference(nodes: list[str], flags: dict[Edge, dict[str, bool]], min_size: int) -> list[tuple]:
    edges = list(flags)
    reach = {n: reachable(edges, n) for n in nodes}
    components = {frozenset({n} | {m for m in reach[n] if n in reach[m]}) for n in nodes}
    out = []
    for component in components:
        modules = tuple(sorted(component))
        if len(modules) == 1:
            if (modules[0], modules[0]) not in flags:
                continue
        elif len(modules) < min_size:
            continue
        inside = sorted(e for e in edges if e[0] in component and e[1] in component)
        eager = [e for e in inside if not flags[e]["deferred"]]
        import_time = any(n in reachable(eager, n) for n in modules)
        out.append(
            (
                modules,
                tuple((e, flags[e]["deferred"]) for e in inside),
                sum(flags[e]["type_checking_only"] for e in inside),
                sum(flags[e]["deferred"] for e in inside),
                import_time,
            )
        )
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


def test_cycles_match_brute_force() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        nodes, edges = tc.draw(digraphs(max_nodes=6, self_loops=True))
        flags = {
            edge: {
                "deferred": tc.draw(gs.booleans()),
                "type_checking_only": tc.draw(gs.booleans()),
            }
            for edge in edges
        }
        graph = to_digraph(nodes, edges)
        for (source, target), data in flags.items():
            graph[source][target].update(data)
        min_size = tc.draw(gs.integers(2, 3))
        exclude = tc.draw(gs.booleans())

        full = reference(nodes, flags, min_size)
        kept = {e: f for e, f in flags.items() if not (exclude and f["type_checking_only"])}
        expected = reference(nodes, kept, min_size)
        scan = scan_cycles(graph, min_size=min_size, exclude_type_checking=exclude)
        assert observed(scan.cycles) == expected
        assert scan.excluded_type_checking_edges == (sum(c[2] for c in full) if exclude else 0)

        shapes["none"] += not full
        shapes["several"] += len(full) > 1
        shapes["self_loop_only"] += any(len(c[0]) == 1 for c in full)
        shapes["big"] += any(len(c[0]) > 3 for c in full)
        shapes["not_import_time"] += any(not c[4] for c in full)
        shapes["import_time_outranks_size"] += any(
            a[4] and not b[4] and len(a[0]) < len(b[0]) for a in full for b in full
        )
        shapes["exclusion_changes_answer"] += exclude and full != expected
        pairs = [e for e in edges if e[0] < e[1] and (e[1], e[0]) in edges]
        shapes["pair_under_min_size"] += min_size == 3 and bool(pairs) and not full

    run()
    wanted = ["none", "several", "self_loop_only", "big", "not_import_time"]
    wanted += ["import_time_outranks_size", "exclusion_changes_answer", "pair_under_min_size"]
    assert all(shapes[k] for k in wanted), shapes
