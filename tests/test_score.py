from __future__ import annotations

import networkx as nx
import pytest

from archy.score import (
    _gini,
    _normalize_q,
    compute_acyclicity,
    compute_complexity,
    compute_depth,
    compute_equality,
    compute_modularity,
    compute_modularity_weighted,
    compute_score,
)


def _g(*edges: tuple[str, str]) -> nx.DiGraph:
    g: nx.DiGraph = nx.DiGraph()
    for u, v in edges:
        g.add_edge(u, v, lines=(1,))
    return g


# --- Gini ---------------------------------------------------------------------


def test_gini_perfect_equality():
    assert _gini([1, 1, 1, 1]) == 0.0


def test_gini_perfect_inequality():
    # All mass on one element. With n=4 and only x_4 > 0, the sorted formula
    # yields G = 0.75 (the maximum for n=4).
    assert _gini([0, 0, 0, 4]) == pytest.approx(0.75)


def test_gini_all_zero_returns_zero():
    assert _gini([0, 0, 0]) == 0.0


def test_gini_empty_returns_zero():
    assert _gini([]) == 0.0


# --- modularity ---------------------------------------------------------------


def test_modularity_trivial_graph_is_vacuously_perfect():
    g: nx.DiGraph = nx.DiGraph()
    g.add_node("a")
    score, n_comm, _ = compute_modularity(g)
    assert score == 1.0
    assert n_comm == 1


def test_modularity_two_disjoint_clusters_is_high():
    # Two disconnected triangles: clear community structure.
    g = _g(("a", "b"), ("b", "c"), ("c", "a"), ("x", "y"), ("y", "z"), ("z", "x"))
    score, n_comm, _ = compute_modularity(g)
    assert n_comm >= 2
    assert score > 0.3


def test_normalize_q_clamps_outside_the_newman_range():
    """`(Q + 0.5) / 1.5` maps [-0.5, 1.0] onto [0, 1]; anything outside clamps.

    Hand-worked: -0.8 -> -0.3 / 1.5 = -0.2, clamped to 0.0; 1.3 -> 1.8 / 1.5 =
    1.2, clamped to 1.0; the two endpoints land exactly on 0.0 and 1.0; 0.25 ->
    0.75 / 1.5 = 0.5. Called directly because no graph in this file produces a
    negative Q, so the clamp is unreachable through `compute_modularity` and
    deleting it left the old test green (#440).
    """
    assert _normalize_q(-0.8) == 0.0
    assert _normalize_q(1.3) == 1.0
    assert _normalize_q(-0.5) == 0.0
    assert _normalize_q(1.0) == 1.0
    assert _normalize_q(0.25) == pytest.approx(0.5)


def test_modularity_of_a_complete_digraph_is_the_zero_q_baseline():
    """A 4-node "everything points everywhere" graph has no community structure
    to find: greedy detection returns one community covering every node, whose
    raw Q is exactly 0.0, normalizing to (0.0 + 0.5) / 1.5 = 1/3.
    """
    g = _g(*[(f"n{i}", f"n{j}") for i in range(4) for j in range(4) if i != j])
    score, n_comm, raw_q = compute_modularity(g)
    assert raw_q == 0.0
    assert n_comm == 1
    assert score == pytest.approx(1 / 3)


# --- acyclicity ---------------------------------------------------------------


def test_acyclicity_no_cycles_is_one():
    g = _g(("a", "b"), ("b", "c"))
    score, n, tangle = compute_acyclicity(g)
    assert score == 1.0
    assert n == 0
    assert tangle == 0.0


def test_acyclicity_full_graph_in_cycle_is_zero():
    # All 2 nodes inside one SCC: tangle_ratio = 1.0, score = 0.
    g = _g(("a", "b"), ("b", "a"))
    score, n, tangle = compute_acyclicity(g)
    assert score == 0.0
    assert n == 1
    assert tangle == 1.0


def test_acyclicity_partial_tangle():
    # 2 of 4 nodes inside a cycle: tangle_ratio = 0.5, score = 0.5.
    g = _g(("a", "b"), ("b", "a"), ("c", "d"))
    score, n, tangle = compute_acyclicity(g)
    assert score == 0.5
    assert n == 1
    assert tangle == 0.5


def test_acyclicity_two_small_cycles():
    # 4 of 4 nodes inside cycles (two 2-node SCCs): tangle_ratio = 1.0.
    g = _g(("a", "b"), ("b", "a"), ("x", "y"), ("y", "x"))
    score, n, tangle = compute_acyclicity(g)
    assert score == 0.0
    assert n == 2
    assert tangle == 1.0


def test_acyclicity_small_cycle_in_large_graph():
    # 9-node DAG chain (n0..n8) plus a 2-node cycle ({a, b}).
    # Tangle ratio = 2/11; the headline win over the old 1/(1+N)
    # formula, which would have given 0.5 regardless of graph size.
    edges = [(f"n{i}", f"n{i + 1}") for i in range(8)]
    edges.extend([("a", "b"), ("b", "a")])
    g = _g(*edges)
    score, n, tangle = compute_acyclicity(g)
    assert tangle == pytest.approx(2 / 11)
    assert score == pytest.approx(1 - 2 / 11)
    assert n == 1


# --- depth --------------------------------------------------------------------


def test_depth_empty_graph_is_one():
    g: nx.DiGraph = nx.DiGraph()
    score, depth = compute_depth(g)
    assert score == 1.0
    assert depth == 0


def test_depth_linear_chain():
    g = _g(("a", "b"), ("b", "c"), ("c", "d"))
    score, depth = compute_depth(g)
    assert depth == 3
    assert score == pytest.approx(1.0 / (1 + 3 / 8))


def test_depth_collapses_cycles_via_condensation():
    # a <-> b -> c. The cycle {a, b} condenses to a single node, so the
    # condensation depth is 1 (one edge from {a,b} to {c}).
    g = _g(("a", "b"), ("b", "a"), ("b", "c"))
    _, depth = compute_depth(g)
    assert depth == 1


def test_depth_score_decreases_as_chain_grows():
    short = _g(("a", "b"))
    long = _g(*((f"n{i}", f"n{i + 1}") for i in range(10)))
    short_score, _ = compute_depth(short)
    long_score, _ = compute_depth(long)
    assert long_score < short_score


# --- equality -----------------------------------------------------------------


def test_equality_uniform_out_degree_is_one():
    # 3-cycle gives every node out-degree 1 (uniform).
    g = _g(("a", "b"), ("b", "c"), ("c", "a"))
    score, gini = compute_equality(g)
    assert gini == 0.0
    assert score == 1.0


def test_equality_one_god_module_low():
    # `god` has out-degree 4; everyone else 0.
    g = _g(("god", "a"), ("god", "b"), ("god", "c"), ("god", "d"))
    score, gini = compute_equality(g)
    assert gini > 0.7
    assert score < 0.3


def test_equality_empty_graph_is_one():
    g: nx.DiGraph = nx.DiGraph()
    score, gini = compute_equality(g)
    assert score == 1.0
    assert gini == 0.0


# --- modularity (call-weighted diagnostic) -----------------------------------


def test_modularity_weighted_with_no_call_counts_matches_unweighted():
    # No call_count anywhere on the graph; the weight=1 fallback means every
    # edge weighs the same, so the weighted partition and the unweighted
    # partition agree exactly. This is the invariant that lets the diagnostic
    # be interpreted as "calls amplify / cross community structure" relative
    # to a baseline of "calls are not informative."
    g = _g(("a", "b"), ("b", "c"), ("c", "a"), ("x", "y"), ("y", "z"), ("z", "x"))
    _, _, raw_q_unweighted = compute_modularity(g)
    _, _, raw_q_weighted = compute_modularity_weighted(g)
    assert raw_q_weighted == pytest.approx(raw_q_unweighted)


def test_modularity_weighted_does_not_mutate_input_graph():
    # The weight policy needs a per-edge `_w` attribute; the function must
    # operate on a copy so callers that recompute on the same graph
    # (`archy diff`, MCP loop) see stable inputs.
    g = _g(("a", "b"), ("b", "c"))
    compute_modularity_weighted(g)
    for _, _, data in g.edges(data=True):
        assert "_w" not in data


def test_modularity_weighted_reads_call_count_attribute():
    # Two disjoint pairs joined by a heavily-called bridge edge. Bumping
    # the bridge's call_count up changes Q under the weighted partition
    # because the algorithm now sees a dominant single-edge structure.
    # We don't try to predict the greedy algorithm's partition choice;
    # we just assert that the raw Q values differ between two graphs
    # that are topologically identical and differ only in call_count.
    # This is the unit-level evidence that weights flow through; the
    # bench (bench/call_weighted_modularity_results.md) is the real
    # behavioral evidence on production-shaped graphs.
    edges = [("a", "b"), ("b", "a"), ("c", "d"), ("d", "c"), ("a", "c")]
    g_light: nx.DiGraph = nx.DiGraph()
    g_heavy: nx.DiGraph = nx.DiGraph()
    for u, v in edges:
        g_light.add_edge(u, v, call_count=1)
        g_heavy.add_edge(u, v, call_count=1)
    g_heavy["a"]["c"]["call_count"] = 1000  # the bridge edge gets heavy traffic
    _, _, q_light = compute_modularity_weighted(g_light)
    _, _, q_heavy = compute_modularity_weighted(g_heavy)
    assert q_light != pytest.approx(q_heavy)


def test_modularity_weighted_trivial_graph_is_vacuously_perfect():
    g: nx.DiGraph = nx.DiGraph()
    g.add_node("a")
    score, n_comm, raw_q = compute_modularity_weighted(g)
    assert score == 1.0
    assert n_comm == 1
    assert raw_q == 1.0


def test_skipping_the_call_weighted_diagnostic_changes_only_its_two_inputs():
    """The score and every other input are the same with or without it (#813)."""
    g = _g(("a", "b"), ("b", "c"), ("c", "a"), ("x", "y"), ("y", "z"), ("z", "x"))
    full = compute_score(g)
    assert full.inputs.raw_modularity_weighted != 0.0
    assert full.inputs.modularity_weighted_community_count == 2

    lean = compute_score(g, call_weighted=False)

    assert lean.inputs.raw_modularity_weighted == 0.0
    assert lean.inputs.modularity_weighted_community_count == 0
    restored = lean.inputs.model_copy(
        update={
            "raw_modularity_weighted": full.inputs.raw_modularity_weighted,
            "modularity_weighted_community_count": 2,
        }
    )
    assert lean.model_copy(update={"inputs": restored}) == full


# --- complexity ---------------------------------------------------------------


def test_complexity_no_functions_is_vacuously_one():
    # No functions => no CC signal => cannot pull the geomean down.
    assert compute_complexity(cc_mean=0.0, function_count=0) == 1.0


def test_complexity_small_project_is_vacuously_one():
    # Below the small-project threshold, cc_mean is statistically unstable
    # (one branchy dispatcher dominates the average), so the axis returns
    # 1.0 rather than penalize on noisy data.
    assert compute_complexity(cc_mean=8.0, function_count=19) == 1.0


def test_complexity_threshold_activates_at_twenty_functions():
    # At exactly the threshold the formula kicks in.
    assert compute_complexity(cc_mean=3.0, function_count=20) == pytest.approx(0.75)


def test_complexity_floor_cc_mean_of_one_is_one():
    # cc_mean=1 means every function has exactly one branch-free path:
    # the theoretical floor; the axis cannot do better.
    assert compute_complexity(cc_mean=1.0, function_count=100) == 1.0


def test_complexity_ceiling_cc_mean_of_nine_is_zero():
    assert compute_complexity(cc_mean=9.0, function_count=100) == 0.0


def test_complexity_above_ceiling_clamps_to_zero():
    assert compute_complexity(cc_mean=12.5, function_count=100) == 0.0


def test_complexity_linear_midpoint():
    # cc_mean=5 sits at (5 - 1) / 8 = 0.5, so the axis returns 1 - 0.5 = 0.5.
    assert compute_complexity(cc_mean=5.0, function_count=100) == pytest.approx(0.5)


def test_complexity_bench_anchor_points():
    # Anchors from RESEARCH_METRICS.md sec 17. Verify the formula matches
    # what the docs claim so a future normalization tweak can't silently
    # invalidate the published interpretation bands.
    # mkdocs: cc_mean 1.77 -> 0.904
    assert compute_complexity(cc_mean=1.77, function_count=1_277) == pytest.approx(0.904, abs=1e-3)
    # archy: cc_mean 3.73 -> 0.659
    assert compute_complexity(cc_mean=3.73, function_count=157) == pytest.approx(0.659, abs=1e-3)
    # msgspec: cc_mean 5.33 -> 0.459
    assert compute_complexity(cc_mean=5.33, function_count=63) == pytest.approx(0.459, abs=1e-3)


# --- compute_score ------------------------------------------------------------


def test_compute_score_clean_dag_is_high():
    # Two disjoint chains - clean structure, uniform out-degree, modular.
    g = _g(
        ("a", "b"),
        ("b", "c"),
        ("c", "d"),
        ("e", "f"),
        ("f", "g"),
        ("g", "h"),
    )
    s = compute_score(g)
    assert s.acyclicity == 1.0
    assert s.inputs.cycle_count == 0
    assert s.overall > 0.5  # high but not necessarily >0.7 with greedy partition


def test_compute_score_with_cycle_is_lower():
    # Use big enough graphs that greedy modularity returns positive Q on
    # both, so a non-zero baseline is comparable.
    edges_clean = [("a", "b"), ("b", "c"), ("d", "e"), ("e", "f"), ("g", "h")]
    edges_cyclic = [*edges_clean, ("c", "a")]  # introduces one 3-node cycle
    clean = compute_score(_g(*edges_clean))
    cyclic = compute_score(_g(*edges_cyclic))
    # 3 of 8 nodes inside the cycle: tangle_ratio = 0.375, acyclicity = 0.625.
    assert cyclic.acyclicity == pytest.approx(0.625)
    assert clean.acyclicity == 1.0
    # Cycles definitely lower the overall score because acyclicity drops.
    assert cyclic.overall < clean.overall


def test_compute_score_geometric_mean_combines_multiplicatively():
    # Sanity check that overall is the geometric mean of the five
    # sub-metrics (complexity promoted from diagnostic in v0.20),
    # not their arithmetic mean.
    s = compute_score(_g(("a", "b")))
    expected = (s.modularity * s.acyclicity * s.depth * s.equality * s.complexity) ** 0.2
    assert s.overall == pytest.approx(expected)


def test_compute_score_axes_are_hand_worked_for_a_cycle_plus_tail():
    """Every axis of `a -> b -> c -> a` plus `d -> a`, worked by hand.

    modularity: greedy detection finds a single community covering the graph,
      so raw Q is 0.0 and the axis is (0.0 + 0.5) / 1.5 = 1/3.
    acyclicity: 3 of the 4 nodes sit in the SCC {a, b, c}, so tangle = 3/4 and
      the axis is 1 - 0.75 = 0.25.
    depth: the condensation is `d -> {a, b, c}`, a single edge, so the longest
      path is 1 and the axis is 1 / (1 + 1/8) = 8/9.
    equality: every node has out-degree exactly 1, so the Gini coefficient is
      0.0 and the axis is 1 - 0.0 = 1.0.
    complexity: the graph is synthetic and carries no function counts, so the
      axis is its no-functions value, 1.0.
    overall: (1/3 * 1/4 * 8/9 * 1 * 1) ** 0.2 = (2/27) ** 0.2 = 0.5942.

    Replaces a loop asserting `0.0 <= value <= 1.0` and `math.isfinite`, which
    every axis satisfies by its own formula (each is clamped, or a ratio whose
    numerator cannot exceed its denominator), and whose measured values sat
    nowhere near a boundary. Halving the acyclicity penalty passed it (#441).
    """
    s = compute_score(_g(("a", "b"), ("b", "c"), ("c", "a"), ("d", "a")))

    assert s.modularity == pytest.approx(1 / 3)
    assert s.acyclicity == pytest.approx(0.25)
    assert s.depth == pytest.approx(8 / 9)
    assert s.equality == pytest.approx(1.0)
    assert s.complexity == pytest.approx(1.0)
    assert s.overall == pytest.approx((2 / 27) ** 0.2)


def test_cc_aggregates_roll_up_from_node_attrs():
    # Synthesize a graph with explicit per-node CC attributes; the score
    # roll-up reads these without re-parsing anything, so a unit test on
    # ScoreInputs can verify the math without going through tree-sitter.
    g = nx.DiGraph()
    g.add_node("m1", external=False, function_count=2, cc_sum=5, cc_max=4)
    g.add_node("m2", external=False, function_count=3, cc_sum=6, cc_max=3)
    g.add_node("m3", external=False, function_count=0, cc_sum=0, cc_max=0)
    g.add_edge("m1", "m2")
    s = compute_score(g)
    assert s.inputs.function_count == 5
    assert s.inputs.cc_total == 11
    assert s.inputs.cc_max == 4
    assert s.inputs.cc_mean == pytest.approx(11 / 5)


def test_cc_aggregates_with_no_functions_are_zero():
    g = nx.DiGraph()
    g.add_node("m", external=False)
    s = compute_score(g)
    assert s.inputs.function_count == 0
    assert s.inputs.cc_total == 0
    assert s.inputs.cc_max == 0
    assert s.inputs.cc_mean == 0.0


@pytest.mark.parametrize("compute", [compute_modularity, compute_modularity_weighted])
@pytest.mark.parametrize(
    ("nodes", "edges", "communities"),
    [
        ([], [], 1),
        (["a"], [], 1),
        (["a", "b", "c"], [], 3),
        (["a"], [("a", "a")], 1),
        (["a", "b"], [("a", "a")], 2),
    ],
    ids=["empty", "one-node", "no-edges", "one-node-self-loop", "only-self-imports"],
)
def test_a_graph_with_nothing_to_partition_is_vacuously_modular(
    compute, nodes: list[str], edges: list[tuple[str, str]], communities: int
):
    """The answer itself for both, not that the two agree."""
    graph = nx.DiGraph()
    graph.add_nodes_from(nodes)
    graph.add_edges_from(edges)

    assert compute(graph) == (1.0, communities, 1.0)


@pytest.mark.parametrize("compute", [compute_modularity, compute_modularity_weighted])
def test_two_connected_nodes_are_partitioned_not_waved_through(compute):
    """The smallest graph with something to partition. One community holds both
    nodes, so Q = 1 - 1 = 0, and the normalized score is (0 + 0.5) / 1.5 = 1/3.
    """
    graph = nx.DiGraph([("a", "b")])

    score, communities, raw_q = compute(graph)

    assert (communities, raw_q) == (1, pytest.approx(0.0))
    assert score == pytest.approx(1 / 3)


@pytest.mark.parametrize("compute", [compute_modularity, compute_modularity_weighted])
def test_modularity_ignores_self_imports(compute):
    # Each source imports both targets. Every directed edge has its expected
    # weight (2 * 2 / 4 = 1), so no partition has positive Q (#1596).
    g = _g(("c", "a"), ("c", "b"), ("d", "a"), ("d", "b"))
    g.add_edge("a", "a", call_count=9)

    score, communities, raw_q = compute(g)

    assert raw_q == pytest.approx(0.0)
    assert score == pytest.approx(1 / 3)
    assert communities == 1
    assert g.has_edge("a", "a")


def test_equality_ignores_self_import_out_degree():
    # #752: `pkg.box` does `from . import box as box`, which the graph builder
    # records as an edge. That is not an efferent edge (nothing executes), so
    # the dispersion must match the same graph without the loop. Hand-worked:
    # `a` has out-degree 1 and `b` has 0, so gini([0, 1]) = 1 / (2 * 1) = 0.5
    # and equality = 0.5. Counting the loop gives [1, 2], gini = 1/6 and
    # equality = 5/6.
    with_loop = _g(("a", "b"), ("b", "b"))
    without_loop = _g(("a", "b"))
    assert with_loop.has_edge("b", "b")  # the fixture reaches the branch

    assert compute_equality(with_loop) == compute_equality(without_loop)
    assert compute_equality(with_loop) == (0.5, 0.5)
