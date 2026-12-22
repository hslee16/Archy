"""The longest import chain facts (#1721) against brute-force path enumeration."""

from __future__ import annotations

from collections import Counter
from itertools import pairwise

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.depth_chain import MAX_STEP_MODULES, find_depth_chain
from tests.hegel_oracles import groups, longest_chains
from tests.hegel_support import hegel_test, to_digraph


@hegel.composite
def layered_graphs(tc: hegel.TestCase):
    """Cycle groups of 1 to 7 modules (a ring each) with random imports between them.

    A uniformly random digraph dense enough to hold a long chain is one big
    cycle, so the groups are built on purpose and names are shuffled.
    """
    sizes = tc.draw(gs.lists(gs.sampled_from([1, 1, 1, 2, 3, 6, 7]), min_size=1, max_size=5))
    names = tc.draw(gs.permutations([f"m{i:02}" for i in range(sum(sizes))]))
    blobs, start = [], 0
    for size in sizes:
        blobs.append(names[start : start + size])
        start += size
    edges = []
    for blob in blobs:
        if len(blob) > 1:
            edges += [(a, blob[(i + 1) % len(blob)]) for i, a in enumerate(blob)]
    for i in range(len(blobs)):
        for j in range(i + 1, len(blobs)):
            for _ in range(tc.draw(gs.sampled_from([0, 0, 1, 1, 2, 3]))):
                edge = (
                    tc.draw(gs.sampled_from(blobs[i])),
                    tc.draw(gs.sampled_from(blobs[j])),
                )
                if edge not in edges:
                    edges.append(edge)
    for node in tc.draw(gs.lists(gs.sampled_from(names), max_size=2, unique=True)):
        if (node, node) not in edges:
            edges.append((node, node))
    in_tests = set(tc.draw(gs.lists(gs.sampled_from(names), unique=True)))
    if tc.draw(gs.booleans()):  # whole steps under tests/, not single members
        for blob in blobs:
            if in_tests.intersection(blob):
                in_tests.update(blob)
    return names, edges, in_tests


def test_the_chain_facts_match_brute_force_enumeration() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        nodes, edges, in_tests = tc.draw(layered_graphs())
        graph = to_digraph(nodes, edges)
        graph.graph["relative_paths"] = {
            n: f"tests/{n}.py" if n in in_tests else f"pkg/{n}.py" for n in nodes
        }
        for i, (source, target) in enumerate(edges):
            graph.edges[source, target].update(lines=(i + 1,), names=(f"n{i}",))

        chain = find_depth_chain(graph)
        chains = longest_chains(nodes, edges)
        links = len(chains[0]) - 1
        if links == 0:
            assert chain is None
            seen["depth 0"] += 1
            return
        assert chain is not None

        def all_tests(step: tuple[str, ...]) -> bool:
            return all(m in in_tests for m in step)

        best = min(chains)  # by member names, step by step
        assert chain.depth == links
        assert chain.ties == len(chains)
        assert [(s.modules, s.size) for s in chain.steps] == [
            (step[:MAX_STEP_MODULES], len(step)) for step in best
        ]
        assert chain.test_rooted == all_tests(best[0])
        assert chain.test_rooted_ties == sum(all_tests(c[0]) for c in chains)
        assert len(chain.hops) == links
        for hop, (source_step, target_step) in zip(chain.hops, pairwise(best), strict=True):
            found = sorted((a, b) for a, b in edges if a in source_step and b in target_step)
            i = edges.index(found[0])
            assert (hop.link.source, hop.link.target) == found[0]
            assert (hop.link.lines, hop.link.names) == ((i + 1,), (f"n{i}",))
            assert hop.imports == len(found)
            seen["several imports on a hop"] += len(found) > 1

        seen["tied"] += len(chains) > 1
        seen["unique"] += len(chains) == 1
        seen["truncated step"] += any(len(s) > MAX_STEP_MODULES for s in best)
        seen["test rooted"] += chain.test_rooted
        seen["product rooted"] += not chain.test_rooted
        seen["ties of both roots"] += 0 < chain.test_rooted_ties < chain.ties
        seen["mixed cycle root"] += len(best[0]) > 1 and 0 < len(in_tests & set(best[0])) < len(
            best[0]
        )
        seen["cycle step"] += any(len(g) > 1 for g in set(groups(nodes, edges).values()))

    run()
    for shape in (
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
    ):
        assert seen[shape] > 0, (shape, seen)
