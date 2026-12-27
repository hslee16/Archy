"""The longest import chain facts (#1721) against brute-force path enumeration."""

from __future__ import annotations

from itertools import accumulate, combinations, pairwise

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.depth_chain import MAX_STEP_MODULES, find_depth_chain
from tests.hegel_oracles import longest_chains
from tests.hegel_support import hegel_test, to_digraph


def _ring(blob: list[str]) -> list[tuple[str, str]]:
    if len(blob) < 2:
        return []
    return [(a, blob[(i + 1) % len(blob)]) for i, a in enumerate(blob)]


def _between(tc: hegel.TestCase, first: list[str], second: list[str]) -> list[tuple[str, str]]:
    count = tc.draw(gs.sampled_from([0, 0, 1, 1, 2, 3]))
    edge = gs.tuples(gs.sampled_from(first), gs.sampled_from(second))
    return [tc.draw(edge) for _ in range(count)]


def _in_tests(tc: hegel.TestCase, blobs: list[list[str]], names: list[str]) -> set[str]:
    chosen = set(tc.draw(gs.lists(gs.sampled_from(names), unique=True)))
    if tc.draw(gs.booleans()):  # whole steps under tests/, not single members
        for blob in blobs:
            if chosen.intersection(blob):
                chosen.update(blob)
    return chosen


@hegel.composite
def layered_graphs(tc: hegel.TestCase):
    """Cycle groups of 1 to 7 modules (a ring each) with random imports between them.

    A uniformly random digraph dense enough to hold a long chain is one big
    cycle, so the groups are built on purpose and names are shuffled.
    """
    sizes = tc.draw(gs.lists(gs.sampled_from([1, 1, 1, 2, 3, 6, 7]), min_size=1, max_size=5))
    names = tc.draw(gs.permutations([f"m{i:02}" for i in range(sum(sizes))]))
    ends = list(accumulate(sizes))
    blobs = [names[end - size : end] for size, end in zip(sizes, ends, strict=True)]
    edges = [edge for blob in blobs for edge in _ring(blob)]
    for first, second in combinations(blobs, 2):
        edges += _between(tc, first, second)
    loops = tc.draw(gs.lists(gs.sampled_from(names), max_size=2, unique=True))
    edges += [(node, node) for node in loops]
    return names, list(dict.fromkeys(edges)), _in_tests(tc, blobs, names)


def _graph(nodes, edges, in_tests):
    """The graph archy takes, each edge stamped with its position in `edges`."""
    graph = to_digraph(nodes, edges)
    graph.graph["relative_paths"] = {
        n: f"tests/{n}.py" if n in in_tests else f"pkg/{n}.py" for n in nodes
    }
    for i, (source, target) in enumerate(edges):
        graph.edges[source, target].update(lines=(i + 1,), names=(f"n{i}",))
    return graph


def _check_hops(chain, best, edges) -> bool:
    """Assert each hop; return whether any stands for several imports."""
    several = False
    for hop, (source_step, target_step) in zip(chain.hops, pairwise(best), strict=True):
        found = sorted((a, b) for a, b in edges if a in source_step and b in target_step)
        i = edges.index(found[0])
        assert (hop.link.source, hop.link.target) == found[0]
        assert (hop.link.lines, hop.link.names) == ((i + 1,), (f"n{i}",))
        assert hop.imports == len(found)
        several |= len(found) > 1
    return several


def _check_chain(chain, chains, edges, in_tests) -> set[str]:
    """Assert every fact of `chain`; return the shapes this case reached."""

    def all_tests(step: tuple[str, ...]) -> bool:
        return set(step) <= in_tests

    best = min(chains)  # by member names, step by step
    assert chain.depth == len(best) - 1
    assert chain.ties == len(chains)
    assert [(s.modules, s.size) for s in chain.steps] == [
        (step[:MAX_STEP_MODULES], len(step)) for step in best
    ]
    assert chain.test_rooted == all_tests(best[0])
    assert chain.test_rooted_ties == sum(all_tests(c[0]) for c in chains)
    several = _check_hops(chain, best, edges)
    reached = {
        "several imports on a hop": several,
        "tied": len(chains) > 1,
        "unique": len(chains) == 1,
        **_step_shapes(best, in_tests),
        **_root_shapes(chain),
    }
    return {shape for shape, hit in reached.items() if hit}


def _step_shapes(best: tuple, in_tests: set[str]) -> dict[str, bool]:
    root = set(best[0])
    return {
        "truncated step": any(len(s) > MAX_STEP_MODULES for s in best),
        "mixed cycle root": bool(in_tests & root) and not root <= in_tests,
        "cycle step": any(len(s) > 1 for s in best),
    }


def _root_shapes(chain) -> dict[str, bool]:
    return {
        "test rooted": chain.test_rooted,
        "product rooted": not chain.test_rooted,
        "ties of both roots": 0 < chain.test_rooted_ties < chain.ties,
    }


def test_the_chain_facts_match_brute_force_enumeration() -> None:
    seen: set[str] = set()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        nodes, edges, in_tests = tc.draw(layered_graphs())
        chain = find_depth_chain(_graph(nodes, edges, in_tests))
        chains = longest_chains(nodes, edges)
        if len(chains[0]) == 1:
            assert chain is None
            seen.add("depth 0")
            return
        assert chain is not None
        seen.update(_check_chain(chain, chains, edges, in_tests))

    run()
    assert seen == {
        "depth 0",
        "several imports on a hop",
        "tied",
        "unique",
        "truncated step",
        "test rooted",
        "product rooted",
        "ties of both roots",
        "mixed cycle root",
        "cycle step",
    }
