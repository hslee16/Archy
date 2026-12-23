"""Property tests for the DSM: ordering, back edges, grouping, scope and DSM diff."""

from __future__ import annotations

import tempfile
from collections import Counter
from itertools import permutations
from pathlib import Path

import pytest

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.dsm import build_dsm, diff_dsm, read_dsm, summarize_dsm, write_dsm
from archy.dsm_fas import back_edge_order
from tests.hegel_analysis_oracles import components, distances_to, reach, sparse_digraphs
from tests.hegel_support import hegel_test, to_digraph

GROUPINGS = ("topological", "layer", "community")


def _backward(order: tuple[str, ...] | list[str], edges: set[tuple[str, str]]) -> int:
    at = {name: i for i, name in enumerate(order)}
    return sum(1 for u, v in edges if u in at and v in at and at[u] > at[v])


def _best(members: frozenset[str], edges: set[tuple[str, str]]) -> tuple[int, tuple[str, ...]]:
    """Fewest backward edges over every order, and the first order (by name) reaching it."""
    return min((_backward(order, edges), order) for order in permutations(sorted(members)))


def _named_cells(dsm) -> dict[tuple[str, str], float]:
    return {(dsm.ordering[c.row], dsm.ordering[c.col]): c.weight for c in dsm.cells}


@hegel_test(test_cases=150)
def _layout(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=6))
    calls = {e: tc.draw(gs.integers(0, 3)) for e in edges}
    weight = tc.draw(gs.sampled_from(["imports", "calls"]))
    graph = to_digraph(nodes, edges)
    graph.add_node("os", external=True)
    graph.add_edge(nodes[0], "os")
    for edge, count in calls.items():
        graph.edges[edge]["call_count"] = count
    edge_set = set(edges)
    groups_of = components(nodes, edge_set)
    minimum = sum(_best(c, edge_set)[0] for c in groups_of)
    closure = reach(nodes, edge_set)
    samples = set()

    for group_by in GROUPINGS:
        dsm = build_dsm(graph, group_by=group_by, weight=weight)
        assert sorted(dsm.ordering) == sorted(nodes)
        assert dsm.ordering == tuple(m for g in dsm.groups for m in g.members)
        assert _named_cells(dsm) == {
            e: float(calls[e] or 1) if weight == "calls" else 1.0 for e in edges
        }
        assert len(dsm.cells) == len(edges)
        summary = summarize_dsm(dsm)
        assert summary.back_edge_count == minimum
        samples.add(summary.back_edges)
        group_of = {m: i for i, g in enumerate(dsm.groups) for m in g.members}
        assert summary.cross_group_edge_count == sum(group_of[u] != group_of[v] for u, v in edges)
        assert [(g.label, g.size) for g in summary.groups] == [
            (g.label, len(g.members)) for g in dsm.groups
        ]

        if group_by == "topological":
            at = {name: i for i, name in enumerate(dsm.ordering)}
            for component in groups_of:
                places = sorted(at[m] for m in component)
                assert places == list(range(places[0], places[0] + len(component)))
            # Across components an importer always precedes what it imports.
            assert all(at[u] < at[v] for u, v in edges if u not in closure[v])
            for g in dsm.groups:
                if g.label == "DAG":
                    assert all(frozenset({m}) in groups_of for m in g.members)
                else:
                    assert frozenset(g.members) in groups_of
                    assert len(g.members) > 1
        elif group_by == "layer":
            condensed = {(u, v) for u, v in edges if u not in closure[v]}

            def depth(node: str, condensed=condensed) -> int:
                own = next(c for c in groups_of if node in c)
                above = [u for u, v in condensed if v in own]
                return max((1 + depth(u) for u in above), default=0)

            expected = {n: depth(n) for n in nodes}
            assert [(g.label, g.members) for g in dsm.groups] == [
                (f"Layer-{d}", tuple(sorted(n for n in nodes if expected[n] == d)))
                for d in sorted(set(expected.values()))
            ]
        else:
            sizes = [len(g.members) for g in dsm.groups]
            assert sizes == sorted(sizes, reverse=True)
            assert all(list(g.members) == sorted(g.members) for g in dsm.groups)

    assert len(samples) == 1
    assert len(next(iter(samples))) == min(minimum, 10)
    seen["back"] += minimum > 0
    seen["two_back"] += minimum > 1
    seen["layers3"] += len(build_dsm(graph, group_by="layer").groups) > 2
    seen["communities"] += len(build_dsm(graph, group_by="community").groups) > 1
    seen["weighted"] += weight == "calls" and any(c > 1 for c in calls.values())


def test_every_grouping_permutes_the_modules_and_counts_the_same_back_edges() -> None:
    seen: Counter[str] = Counter()
    _layout(seen)
    assert set(+seen) == {"back", "two_back", "layers3", "communities", "weighted"}, seen


@hegel_test(test_cases=150)
def _scc_order(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(min_nodes=2, max_nodes=6, self_loops=False))
    ring = tc.draw(gs.permutations(nodes))
    edge_set = set(edges) | set(zip(ring, [*ring[1:], ring[0]], strict=True))
    cost, first = _best(frozenset(nodes), edge_set)
    assert back_edge_order(to_digraph(nodes, sorted(edge_set)), nodes) == first
    seen["cost2"] += cost > 1
    seen["not_alphabetical"] += first != tuple(sorted(nodes))


def test_a_small_component_gets_the_first_order_with_fewest_back_edges() -> None:
    seen: Counter[str] = Counter()
    _scc_order(seen)
    assert seen["cost2"] > 0 and seen["not_alphabetical"] > 0, seen


@hegel_test(test_cases=25)
def _large_scc(tc, seen: Counter[str]) -> None:
    """Above the exact limit of 16. The peel is Eades-Lin-Smyth, whose bound for a
    graph with no 2-cycle is at most m/2 - n/6 backward edges."""
    size = tc.draw(gs.integers(17, 21))
    ring = tc.draw(gs.permutations([f"n{i:02d}" for i in range(size)]))
    edges = set(zip(ring, [*ring[1:], ring[0]], strict=True))
    chords = tc.draw(
        gs.lists(gs.tuples(gs.integers(0, size - 1), gs.integers(0, size - 1)), max_size=40)
    )
    for i, j in chords:
        u, v = ring[i], ring[j]
        if u != v and (v, u) not in edges:
            edges.add((u, v))
    order = back_edge_order(to_digraph(sorted(ring), sorted(edges)), ring)
    assert sorted(order) == sorted(ring)
    back = _backward(order, edges)
    assert 1 <= back <= len(edges) / 2 - size / 6
    if len(edges) == size:
        assert back == 1
        seen["ring"] += 1
    seen["dense"] += len(edges) > size + 10


@hegel_test(test_cases=25)
def _large_funnel(tc) -> None:
    """`w -> each of many -> u -> w`: cutting `u -> w` alone breaks every cycle, and
    the peel finds that only by taking the vertex with most out over in first."""
    size = tc.draw(gs.integers(17, 21))
    w, u, *spokes = tc.draw(gs.permutations([f"n{i:02d}" for i in range(size)]))
    edges = {(w, s) for s in spokes} | {(s, u) for s in spokes} | {(u, w)}
    names = [w, u, *spokes]
    order = back_edge_order(to_digraph(sorted(names), sorted(edges)), names)
    assert sorted(order) == sorted(names)
    assert _backward(order, edges) == 1


def test_a_large_funnel_is_cut_at_its_single_return_edge() -> None:
    _large_funnel()


def test_a_large_component_is_ordered_within_the_peel_bound() -> None:
    seen: Counter[str] = Counter()
    _large_scc(seen)
    assert seen["ring"] > 0 and seen["dense"] > 0, seen


@hegel_test(test_cases=120)
def _scope(tc, seen: Counter[str]) -> None:
    names = ["a", "a.x", "a.y", "ab", "b.x", "b.y"]
    edges = tc.draw(
        gs.lists(
            gs.sampled_from([(u, v) for u in names for v in names if u != v]),
            unique=True,
            max_size=10,
        )
    )
    package = tc.draw(gs.sampled_from([None, "a", "b", "a.x", "zz"]))
    focus = tc.draw(gs.sampled_from([None, "a.x", "ab", "b.y", "zz"]))
    depth = tc.draw(gs.integers(0, 2))
    keep = {n for n in names if package is None or n == package or n.startswith(f"{package}.")}
    graph = to_digraph(names, edges)
    if not keep or (focus is not None and focus not in keep):
        with pytest.raises(ValueError, match="zz" if "zz" in (package, focus) else "focus"):
            build_dsm(graph, package=package, focus=focus, focus_depth=depth)
        seen["refused"] += 1
        return
    inside = {(u, v) for u, v in edges if u in keep and v in keep}
    if focus is not None:
        either_way = inside | {(v, u) for u, v in inside}
        hops = distances_to({focus}, either_way)
        keep = {n for n, d in hops.items() if d <= depth}
        seen["focus_cut"] += len(keep) < len(hops)
        seen["focus_grew"] += len(keep) > 1
    dsm = build_dsm(graph, group_by="topological", package=package, focus=focus, focus_depth=depth)
    assert set(dsm.ordering) == keep
    assert set(_named_cells(dsm)) == {(u, v) for u, v in edges if u in keep and v in keep}
    seen["package"] += package is not None


def test_package_and_focus_keep_exactly_the_named_neighbourhood() -> None:
    seen: Counter[str] = Counter()
    _scope(seen)
    assert set(+seen) == {"refused", "focus_cut", "focus_grew", "package"}, seen


@hegel_test(test_cases=200)
def _diffing(tc, seen: Counter[str]) -> None:
    sides = []
    for _ in range(2):
        nodes, edges = tc.draw(sparse_digraphs(max_nodes=5))
        calls = {e: tc.draw(gs.integers(1, 2)) for e in edges}
        graph = to_digraph(nodes, edges)
        for edge, count in calls.items():
            graph.edges[edge]["call_count"] = count
        dsm = build_dsm(graph, weight="calls", group_by=tc.draw(gs.sampled_from(GROUPINGS)))
        sides.append((set(nodes), {e: float(c) for e, c in calls.items()}, dsm))
    (nodes_a, a, before), (nodes_b, b, after) = sides
    diff = diff_dsm(before, after)

    def triples(named) -> set[tuple[str, str, float]]:
        return {(e.source, e.target, e.weight) for e in named}

    assert triples(diff.added_edges) == {(*e, b[e]) for e in b.keys() - a.keys()}
    assert triples(diff.removed_edges) == {(*e, a[e]) for e in a.keys() - b.keys()}
    assert {
        (e.source, e.target, e.previous_weight, e.weight) for e in diff.weight_changed_edges
    } == {(*e, a[e], b[e]) for e in a.keys() & b.keys() if a[e] != b[e]}
    assert diff.nodes_added == tuple(sorted(nodes_b - nodes_a))
    assert diff.nodes_removed == tuple(sorted(nodes_a - nodes_b))

    with_new = reach(nodes_b, set(b))
    without = reach(nodes_b, a.keys() & b.keys())
    closing = {
        (u, v)
        for u, v in b.keys() - a.keys()
        if u != v and u in with_new[v] and not (v in without[u] and u in without[v])
    }
    assert {(e.source, e.target) for e in diff.cycle_closing_edges} == closing

    # Each cell list and its named twin line up, in the ordering the cells index.
    for cells, named, dsm in (
        (diff.added, diff.added_edges, after),
        (diff.removed, diff.removed_edges, before),
        (diff.new_back_edges, diff.cycle_closing_edges, after),
    ):
        assert [(dsm.ordering[c.row], dsm.ordering[c.col]) for c in cells] == [
            (e.source, e.target) for e in named
        ]
    same = diff_dsm(before, before)
    assert not (same.added or same.removed or same.weight_changed or same.new_back_edges)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "dsm.json"
        write_dsm(after, path)
        assert read_dsm(path) == after
    seen["closing"] += bool(closing)
    seen["added_not_closing"] += bool((b.keys() - a.keys()) - closing)
    seen["weight"] += bool(diff.weight_changed)
    seen["inside_standing_cycle"] += any(
        u != v and v in without[u] and u in without[v] for u, v in b.keys() - a.keys()
    )


def test_dsm_diff_reports_edge_changes_and_the_edges_that_close_cycles() -> None:
    seen: Counter[str] = Counter()
    _diffing(seen)
    wanted = {"closing", "added_not_closing", "weight", "inside_standing_cycle"}
    assert set(+seen) == wanted, seen
