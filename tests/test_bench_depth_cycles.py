"""The candidate measures and the runner of the depth-through-cycles study (#2083).

B is checked against the pre-registered definition written out literally, and
against every simple path of small random graphs, which it must never exceed.
"""

from __future__ import annotations

import random
import statistics
import sys
from itertools import pairwise, permutations, product
from pathlib import Path

import networkx as nx
import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import depth_cycles as dc  # ty: ignore[unresolved-import]  (added to sys.path above)
import depth_cycles_candidates as cand  # ty: ignore[unresolved-import]
import depth_cycles_report as report  # ty: ignore[unresolved-import]


def random_graph(seed: int) -> nx.DiGraph:
    rng = random.Random(seed)
    names = [f"m{i}" for i in range(rng.randint(2, 8))]
    graph = nx.DiGraph()
    graph.add_nodes_from(names)
    graph.add_edges_from(
        (u, v) for u in names for v in names if u != v and rng.random() < 0.2 + seed % 3 * 0.1
    )
    return graph


def condensation_paths(condensed: nx.DiGraph) -> list[list[int]]:
    paths = [[c] for c in condensed]
    for source, target in permutations(condensed, 2):
        paths.extend(nx.all_simple_paths(condensed, source, target))
    return paths


def longest_crossing(inside: nx.DiGraph, start: str | None, end: str | None) -> int:
    """The longest of the shortest routes inside one component; None means any module."""
    lengths = dict(nx.all_pairs_shortest_path_length(inside))
    starts = [start] if start else inside
    ends = [end] if end else inside
    return max(lengths[u][v] for u in starts for v in ends)


def longest_along(graph: nx.DiGraph, members: list[set[str]]) -> int:
    """The longest chain through these components in turn, over every choice of imports."""
    crossings = [
        [(u, v) for u in a for v in graph.successors(u) if v in b] for a, b in pairwise(members)
    ]
    inside = [graph.subgraph(m) for m in members]
    best = 0
    for chosen in product(*crossings):
        starts = [None, *[v for _, v in chosen]]
        ends = [*[u for u, _ in chosen], None]
        total = len(members) - 1 + sum(map(longest_crossing, inside, starts, ends))
        best = max(best, total)
    return best


def as_defined(graph: nx.DiGraph) -> int:
    """B read off the pre-registration: every condensation path, every crossing."""
    condensed = nx.condensation(graph)
    return max(
        (
            longest_along(graph, [condensed.nodes[c]["members"] for c in path])
            for path in condensation_paths(condensed)
        ),
        default=0,
    )


def longest_simple_path(graph: nx.DiGraph) -> int:
    def walk(node: str, seen: frozenset) -> int:
        return max(
            (1 + walk(s, seen | {s}) for s in graph.successors(node) if s not in seen), default=0
        )

    return max(walk(n, frozenset({n})) for n in graph)


def test_weighted_counts_every_module_of_a_cycle():
    """x > (p q r) > y: 1 + 3 + 1 modules on the path, so 4 links."""
    graph = report.graph_of("x>p p>q q>r r>p r>y")

    result = cand.size_weighted(graph)

    assert result.value == 4
    assert result.components == (("x",), ("p", "q", "r"), ("y",))


def test_weighted_takes_the_heaviest_path_not_the_longest():
    """a>(5-cycle) weighs 6 modules; b>c>d>e weighs 4."""
    graph = report.graph_of("a>k k>l l>m m>n n>o o>k b>c c>d d>e")

    assert cand.size_weighted(graph).value == 5


def test_realisable_takes_the_shortcut_through_a_cycle():
    """x, then p straight to r, then y: 3 links, though x p q r y is real and 4."""
    graph = report.graph_of("x>p p>q q>r r>p p>r r>y")

    result = cand.realisable(graph)

    assert result.value == 3
    assert longest_simple_path(graph) == 4


def test_realisable_splits_its_chain_into_links_between_and_inside():
    result = cand.realisable(report.graph_of("x>p p>q q>r r>p r>y"))

    assert result.chain == ("x", "p", "q", "r", "y")
    assert result.steps == (("x",), ("p", "q", "r"), ("y",))
    assert result.sizes == (1, 3, 1)
    assert (result.value, result.between, result.inside) == (4, 2, 2)


def test_realisable_may_leave_a_cycle_where_it_entered_it():
    """w > x > p, p and q in a cycle, p > a > b: 4 links, leaving from p itself."""
    graph = report.graph_of("w>x x>p p>q q>p p>a a>b")

    assert cand.realisable(graph).chain == ("w", "x", "p", "a", "b")


@pytest.mark.parametrize("seed", range(120))
def test_realisable_is_the_definition_and_a_real_chain(seed):
    graph = random_graph(seed)

    result = cand.realisable(graph)

    assert result.value == as_defined(graph)
    assert result.value <= longest_simple_path(graph)
    assert len(set(result.chain)) == len(result.chain) == result.value + 1
    assert all(graph.has_edge(u, v) for u, v in pairwise(result.chain))
    assert cand.size_weighted(graph).value >= longest_simple_path(graph)


@pytest.mark.parametrize("seed", range(20))
def test_neither_measure_depends_on_the_order_the_graph_was_built_in(seed):
    graph = random_graph(seed)
    edges = list(graph.edges)
    random.Random(1).shuffle(edges)
    other = nx.DiGraph()
    other.add_nodes_from(reversed(list(graph)))
    other.add_edges_from(edges)

    assert cand.realisable(other) == cand.realisable(graph)
    assert cand.size_weighted(other) == cand.size_weighted(graph)


def test_no_modules_and_no_imports_are_depth_zero():
    lone = nx.DiGraph()
    lone.add_node("a")

    for graph in (nx.DiGraph(), lone):
        assert cand.size_weighted(graph).value == 0
        assert cand.realisable(graph).value == 0


def test_recalibrated_midpoint_reproduces_todays_median_score():
    """Today's median depth is 4, a score of 8 / 12; A's is 12, so 12 / m = 4 / 8."""
    midpoint = cand.recalibrated_midpoint([2, 4, 9], [6, 12, 40])

    assert midpoint == pytest.approx(24.0)
    assert statistics.median(cand.depth_score(v, midpoint) for v in [6, 12, 40]) == pytest.approx(
        cand.depth_score(4)
    )


def test_spearman_gives_ties_their_average_rank():
    assert cand.ranks([3.0, 1.0, 3.0]) == [2.5, 1.0, 2.5]
    assert cand.spearman([1.0, 2.0, 3.0], [1.0, 9.0, 10.0]) == pytest.approx(1.0)


def test_rises_counts_imports_that_shorten_the_measure():
    graph = report.graph_of("x>p p>q q>r r>p r>y")

    outcome = dc.rises(graph, cand.MEASURES["B"], [("p", "r"), ("y", "x")])

    assert outcome == {"base": 4, "tried": 2, "rose": 1, "worst_drop": 1}
    assert not graph.has_edge("p", "r")


def test_back_imports_run_from_later_to_earlier_and_skip_those_present():
    graph = report.graph_of("a>b b>c c>a")

    assert dc.back_imports(["a", "b", "c"], graph, random.Random(0)) == [("b", "a"), ("c", "b")]


def test_random_imports_are_new_and_stop_when_none_are_left():
    graph = report.graph_of("a>b b>c c>a")

    chosen = dc.random_imports(["a", "b", "c"], graph, 50, random.Random(0))

    assert sorted(chosen) == [("a", "c"), ("b", "a"), ("c", "b")]


def test_generated_graph_has_one_cycle_of_half_the_modules():
    graph = dc.generated_graph()

    assert graph.number_of_nodes() == 10_000
    assert graph.number_of_edges() == 50_000
    sizes = sorted(map(len, nx.strongly_connected_components(graph)), reverse=True)
    assert sizes[:2] == [5000, 1]


def test_weighted_passes_every_fixture_and_realisable_fails_only_the_shortcut():
    assert all(ok for *_, ok in report.g0("A").values())
    failed = [what for what, (*_, ok) in report.g0("B").items() if not ok]
    assert failed == ["a longer route round a cycle that has a shortcut"]


def test_both_measures_say_whether_a_chain_or_a_cycle_was_added():
    assert report.g8("A")
    assert report.g8("B")


def test_the_decision_rule():
    passing = dict.fromkeys(("G0", "G1", "G3", "G4", "G8"), True)
    failing = {**passing, "G0": False}

    assert report.decide({"A": failing, "A2": failing, "B": passing, "C": passing}).startswith(
        "adopt one of B"
    )
    assert report.decide({"A": failing, "A2": failing, "B": failing, "C": passing}).endswith(
        "C ships"
    )
    assert report.decide(dict.fromkeys(("A", "A2", "B", "C"), failing)).startswith("nothing ships")
