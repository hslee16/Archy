"""Property tests for the five score axes, the overall score and the call stats."""

from __future__ import annotations

import math
from collections import Counter
from itertools import combinations

import networkx as nx
import pytest

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.score import compute_score
from tests.hegel_analysis_oracles import (
    components,
    cyclic_components,
    directed_modularity,
    longest_chain,
    partitions,
    sparse_digraphs,
)
from tests.hegel_support import hegel_test, to_digraph


def _close(value: float) -> object:
    return pytest.approx(value, abs=1e-9)


@hegel_test(test_cases=150)
def _acyclicity_and_depth(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=7))
    score = compute_score(to_digraph(nodes, edges), call_weighted=False)
    edge_set = set(edges)
    cyclic = cyclic_components(nodes, edge_set)
    tangled = sum(len(c) for c in cyclic)
    assert score.inputs.cycle_count == len(cyclic)
    assert score.inputs.tangle_ratio == _close(tangled / len(nodes))
    assert score.acyclicity == _close(1 - tangled / len(nodes))
    chain = longest_chain(nodes, edge_set)
    assert score.inputs.max_depth == chain
    assert score.depth == _close(1 / (1 + chain / 8))
    seen["chain3"] += chain >= 3
    seen["self_loop_only"] += any(len(c) == 1 for c in cyclic)
    seen["big_cycle"] += any(len(c) > 2 for c in cyclic)
    seen["acyclic_with_edges"] += bool(edges) and not cyclic


def test_acyclicity_and_depth_match_reachability_definitions() -> None:
    seen: Counter[str] = Counter()
    _acyclicity_and_depth(seen)
    assert min(seen[k] for k in ("chain3", "self_loop_only", "big_cycle")) > 0, seen
    assert seen["acyclic_with_edges"] > 0, seen


def _gini(degrees: list[int]) -> float:
    """The pairwise Gini coefficient, 0 when every degree is 0."""
    mean = sum(degrees) / len(degrees)
    if not mean:
        return 0.0
    return sum(abs(a - b) for a in degrees for b in degrees) / (2 * len(degrees) ** 2 * mean)


@hegel_test(test_cases=150)
def _equality(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=7))
    score = compute_score(to_digraph(nodes, edges), call_weighted=False)
    degrees = [sum(1 for u, v in edges if u == n and v != n) for n in nodes]
    mean = sum(degrees) / len(degrees)
    gini = _gini(degrees)
    assert score.inputs.raw_gini == _close(gini)
    assert score.equality == _close(1 - gini)
    seen["uneven"] += gini > 0.3
    seen["even"] += bool(mean) and gini == 0
    seen["self_loop"] += any(u == v for u, v in edges)
    seen["no_imports"] += mean == 0


def test_equality_is_one_minus_the_pairwise_gini_of_out_degrees() -> None:
    seen: Counter[str] = Counter()
    _equality(seen)
    assert set(+seen) == {"uneven", "even", "self_loop", "no_imports"}, seen


def _merged(p: list[set[str]], i: int, j: int) -> list[set[str]]:
    return [b for k, b in enumerate(p) if k not in (i, j)] + [p[i] | p[j]]


def _no_merge_improves(p: list[set[str]], weights: dict, raw_q: float) -> bool:
    return all(
        directed_modularity(_merged(p, i, j), weights) <= raw_q + 1e-9
        for i, j in combinations(range(len(p)), 2)
    )


def _normalized(raw_q: float) -> float:
    return min(1.0, max(0.0, (raw_q + 0.5) / 1.5))


def _assert_partition_of(
    found: tuple[float, float, int], nodes: list[str], weights: dict[tuple[str, str], int]
) -> None:
    """`raw_q` is the Q of a `count`-block partition that no pairwise merge improves."""
    raw_q, normalized, count = found
    witnesses = [
        p
        for p in partitions(nodes)
        if len(p) == count and directed_modularity(p, weights) == _close(raw_q)
    ]
    assert witnesses, (raw_q, count)

    assert any(_no_merge_improves(p, weights, raw_q) for p in witnesses), (raw_q, witnesses)
    assert normalized == _close(_normalized(raw_q))


def _assert_call_stats(inputs, calls: dict) -> None:
    carrying = [c for c in calls.values() if c > 0]
    assert inputs.call_edge_count == len(carrying)
    assert inputs.total_calls == sum(carrying)
    assert inputs.calls_per_edge == _close(sum(carrying) / len(carrying) if carrying else 0.0)


def _assert_trivial(score, node_count: int) -> None:
    inputs = score.inputs
    assert (score.modularity, inputs.raw_modularity) == (1.0, 1.0)
    assert inputs.community_count == node_count
    assert inputs.raw_modularity_weighted == 1.0


@hegel_test(test_cases=100)
def _modularity(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=5))
    calls = {e: tc.draw(gs.integers(0, 6)) for e in edges}
    graph = to_digraph(nodes, edges)
    for edge, count in calls.items():
        graph.edges[edge]["call_count"] = count
    score = compute_score(graph)
    inputs = score.inputs
    linking = [(u, v) for u, v in edges if u != v]

    _assert_call_stats(inputs, calls)

    if not linking or len(nodes) < 2:
        _assert_trivial(score, len(nodes))
        seen["trivial"] += 1
        return
    _assert_partition_of(
        (inputs.raw_modularity, score.modularity, inputs.community_count),
        nodes,
        dict.fromkeys(linking, 1),
    )
    weights = {e: calls[e] or 1 for e in linking}
    raw = inputs.raw_modularity_weighted
    _assert_partition_of(
        (raw, _normalized(raw), inputs.modularity_weighted_community_count), nodes, weights
    )
    seen["several_communities"] += inputs.community_count > 1
    seen["negative_or_zero_q"] += inputs.raw_modularity <= 1e-9
    seen["weights_matter"] += abs(raw - inputs.raw_modularity) > 1e-6


def test_modularity_is_the_q_of_a_locally_optimal_partition() -> None:
    seen: Counter[str] = Counter()
    _modularity(seen)
    wanted = {"trivial", "several_communities", "negative_or_zero_q", "weights_matter"}
    assert set(+seen) == wanted, seen


@hegel_test(test_cases=150)
def _complexity_and_overall(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=5))
    graph = to_digraph(nodes, edges)
    functions: list[list[int]] = []
    for node in nodes:
        low = tc.draw(gs.sampled_from([1, 9]))  # 9 and up is where the clamp starts
        ccs = tc.draw(gs.lists(gs.integers(low, low + 5), max_size=12))
        functions.append(ccs)
        graph.nodes[node].update(
            function_count=len(ccs), cc_sum=sum(ccs), cc_max=max(ccs, default=0)
        )
    score = compute_score(graph, call_weighted=False)
    every = [cc for ccs in functions for cc in ccs]
    mean = sum(every) / len(every) if every else 0.0
    assert score.inputs.function_count == len(every)
    assert score.inputs.cc_total == sum(every)
    assert score.inputs.cc_max == max(every, default=0)
    assert score.inputs.cc_mean == _close(mean)
    expected = 1.0 if len(every) < 20 else 1 - min(1.0, max(0.0, (mean - 1) / 8))
    assert score.complexity == _close(expected)

    axes = (score.modularity, score.acyclicity, score.depth, score.equality, expected)
    overall = 0.0 if min(axes) == 0 else math.exp(sum(math.log(a) for a in axes) / 5)
    assert score.overall == _close(overall)
    assert all(0 <= a <= 1 for a in axes)
    seen["small"] += 0 < len(every) < 20
    seen["graded"] += len(every) >= 20 and 0 < expected < 1
    seen["clamped"] += len(every) >= 20 and expected == 0
    seen["zero_overall"] += overall == 0
    seen["call_weighted_off"] += score.inputs.raw_modularity_weighted == 0


def test_complexity_and_overall_follow_their_formulas() -> None:
    seen: Counter[str] = Counter()
    _complexity_and_overall(seen)
    wanted = {"small", "graded", "clamped", "zero_overall", "call_weighted_off"}
    assert set(+seen) == wanted, seen


@hegel_test(test_cases=80)
def _renaming(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=7))
    names = tc.draw(gs.permutations([f"z{i}" for i in range(len(nodes))]))
    renamed = dict(zip(nodes, names, strict=True))
    order = tc.draw(gs.permutations(nodes))
    other = nx.DiGraph()
    for node in order:
        other.add_node(renamed[node], external=False)
    other.add_edges_from((renamed[u], renamed[v]) for u, v in reversed(edges))
    a = compute_score(to_digraph(nodes, edges), call_weighted=False)
    b = compute_score(other, call_weighted=False)
    assert (a.acyclicity, a.depth, a.inputs.cycle_count) == (
        b.acyclicity,
        b.depth,
        b.inputs.cycle_count,
    )
    assert a.equality == _close(b.equality)
    seen["cycle_and_chain"] += bool(a.inputs.cycle_count) and len(components(nodes, set(edges))) > 2


def test_structure_axes_do_not_depend_on_names_or_order() -> None:
    seen: Counter[str] = Counter()
    _renaming(seen)
    assert seen["cycle_and_chain"] > 0, seen
