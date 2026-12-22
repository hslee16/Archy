"""`simulate`'s reasons for unmoved axes (#1724), rebuilt from brute-force graph facts.

Modularity's value is read from the report: recomputing greedy communities here
would only be the same networkx call again.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations, combinations_with_replacement

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.simulate import find_simulate
from tests.hegel_oracles import depth, in_cycles, longest_through
from tests.hegel_support import digraphs, hegel_test, to_digraph


def _links(n: int) -> str:
    return "1 link" if n == 1 else f"{n} links"


def _out_counts(nodes, edges) -> dict[str, int]:
    return {n: len({b for a, b in edges if a == n and b != n}) for n in nodes}


def _equality(counts: list[int]) -> float:
    """1 - Gini, by the pairwise-difference definition."""
    total = sum(counts)
    if total == 0:
        return 1.0
    return 1.0 - sum(abs(a - b) for a in counts for b in counts) / (2 * len(counts) * total)


def _depth_reason(nodes, before, after, added, removed) -> str:
    longest = depth(nodes, after)
    if longest == 0:
        return "the longest import chain has 0 links, before and after"
    parts = []
    if removed:
        through = [longest_through(nodes, before, e) for e in removed]
        if longest in through:
            parts.append(
                "a removed import was on a longest chain, but the new graph still has "
                f"a chain of {_links(longest)}"
            )
        else:
            parts.append(f"no removed import was on a longest chain ({_links(longest)})")
    if added:
        through = [t for e in added if (t := longest_through(nodes, after, e)) is not None]
        if not through:
            parts.append("every added import is inside a cycle, which depth counts as one step")
        elif max(through) == longest:
            parts.append(
                f"an added import is on a chain of {_links(longest)}, "
                "as long as the longest and no longer"
            )
        else:
            parts.append(
                f"the longest chain through an added import has {_links(max(through))}, "
                f"short of the longest ({longest})"
            )
    return "; ".join(parts)


def _expected(nodes, before, after, added, removed, modularity_delta) -> dict[str, str]:
    acyclic = [1 - len(in_cycles(nodes, e)) / len(nodes) for e in (before, after)]
    chains = [1 / (1 + depth(nodes, e) / 8) for e in (before, after)]
    equal = [_equality(list(_out_counts(nodes, e).values())) for e in (before, after)]
    deltas = {
        "modularity": modularity_delta,
        "acyclicity": acyclic[1] - acyclic[0],
        "depth": chains[1] - chains[0],
        "equality": equal[1] - equal[0],
        "complexity": 0.0,
    }
    out = {}
    for axis, delta in deltas.items():
        if round(delta, 3) != 0:
            continue
        reason = None
        if not added and not removed:
            reason = "the delta changes no import edge of the graph"
        elif abs(delta) > 1e-12:
            reason = f"it did move, by {delta:+.1e}, which rounds to 0.000"
        elif axis == "complexity":
            reason = (
                "it is computed from the branches inside functions, "
                "which adding or removing imports does not change"
            )
        elif axis == "acyclicity":
            old, new = in_cycles(nodes, before), in_cycles(nodes, after)
            if old == new and not old:
                reason = "no module is in a cycle, before or after"
            elif old == new:
                reason = f"the set of modules in cycles is the same before and after ({len(old)})"
            elif len(old) == len(new):
                reason = (
                    f"{len(old)} module(s) are in cycles before and after, but not the same ones"
                )
        elif all(a == b for a, b in (*added, *removed)):
            reason = "only self-imports changed, which this axis ignores"
        elif axis == "depth":
            reason = _depth_reason(nodes, before, after, added, removed)
        elif axis == "equality":
            old_counts, new_counts = _out_counts(nodes, before), _out_counts(nodes, after)
            if old_counts == new_counts:
                reason = "every module imports as many other modules as it did before"
            elif sorted(old_counts.values()) == sorted(new_counts.values()):
                reason = (
                    "import counts moved between modules, "
                    "but the list of counts across modules is the same"
                )
        if reason:
            out[axis] = reason
    return out


def _level_pairs(n: int) -> list[tuple[tuple[int, ...], tuple[int, ...]]]:
    """Different lists of `n` import counts with the same total and the same Gini."""
    lists = combinations_with_replacement(range(n), n)
    return [
        (a, b)
        for a, b in combinations(lists, 2)
        if sum(a) == sum(b) and abs(_equality(list(a)) - _equality(list(b))) < 1e-12
    ]


_LEVEL_PAIRS = [*_level_pairs(4), *_level_pairs(5)]


def _with_counts(nodes: list[str], counts: tuple[int, ...]) -> list[tuple[str, str]]:
    return [
        (node, target)
        for node, count in zip(nodes, counts, strict=True)
        for target in [t for t in nodes if t != node][:count]
    ]


@hegel.composite
def rebalances(tc: hegel.TestCase):
    """A delta that changes the list of import counts and leaves equality level."""
    first, second = tc.draw(gs.sampled_from(_LEVEL_PAIRS))
    nodes = [f"m{i}" for i in range(len(first))]
    edges = _with_counts(nodes, first)
    after = _with_counts(nodes, tuple(tc.draw(gs.permutations(second))))
    add = [e for e in after if e not in edges]
    remove = [e for e in edges if e not in after]
    return nodes, edges, add, remove


@hegel.composite
def deltas(tc: hegel.TestCase):
    """A graph and an edge delta on it.

    "retarget" swaps one import of a module for another and "shift" moves one
    import between two modules: the shapes that leave an axis level.
    """
    nodes, edges = tc.draw(digraphs(min_nodes=2, max_nodes=6, self_loops=True))
    if tc.draw(gs.booleans()):  # sparse graphs, where chains are long and cycles rare
        edges = tc.draw(gs.lists(gs.sampled_from(edges), max_size=6, unique=True)) if edges else []
    absent = [(a, b) for a in nodes for b in nodes if (a, b) not in edges]
    kind = tc.draw(gs.sampled_from(["random", "retarget", "shift", "self", "no-op"]))
    add: list[tuple[str, str]] = []
    remove: list[tuple[str, str]] = []
    if kind == "no-op":
        add = [tc.draw(gs.sampled_from(edges))] if edges else []
        remove = [tc.draw(gs.sampled_from(absent))] if absent else []
    elif kind == "self":
        node = tc.draw(gs.sampled_from(nodes))
        (remove if (node, node) in edges else add).append((node, node))
    elif kind in ("retarget", "shift") and edges:
        gone = tc.draw(gs.sampled_from(edges))
        remove = [gone]
        options = [e for e in absent if (e[0] == gone[0]) == (kind == "retarget") and e[0] != e[1]]
        if options:
            add = [tc.draw(gs.sampled_from(options))]
    else:
        if absent:
            add = tc.draw(gs.lists(gs.sampled_from(absent), max_size=3, unique=True))
        if edges:
            remove = tc.draw(gs.lists(gs.sampled_from(edges), max_size=3, unique=True))
    tc.assume(add or remove)
    return nodes, edges, add, remove


# A distinctive piece of every reason, so the run can show each was produced.
_REASONS = (
    "changes no import edge",
    "branches inside functions",
    "no module is in a cycle",
    "set of modules in cycles is the same",
    "but not the same ones",
    "only self-imports changed",
    "has 0 links",
    "a removed import was on a longest chain",
    "no removed import was on a longest chain",
    "every added import is inside a cycle",
    "as long as the longest",
    "short of the longest",
    "as many other modules",
    "list of counts across modules",
)


def test_the_reasons_match_the_graph_facts() -> None:
    seen: Counter[str] = Counter()
    seen_level: Counter[str] = Counter()

    @hegel_test(test_cases=600)
    def run(tc: hegel.TestCase) -> None:
        nodes, edges, add, remove = tc.draw(gs.one_of(deltas(), rebalances()))
        report = find_simulate(to_digraph(nodes, edges), add=add, remove=remove)
        added = [e for e in add if e not in edges]
        removed = [e for e in remove if e in edges]
        after = [e for e in edges if e not in removed] + added
        expected = _expected(nodes, edges, after, added, removed, report.score_delta.modularity)
        actual = {u.axis: u.reason for u in report.unmoved_axes}
        assert actual == expected
        old, new = (sorted(_out_counts(nodes, e).values()) for e in (edges, after))
        seen_level["counts changed, equality level"] += old != new and _equality(old) == _equality(
            new
        )
        for reason in actual.values():
            seen.update(piece for piece in _REASONS if piece in reason)

    run()
    assert set(seen) == set(_REASONS), set(_REASONS) - set(seen)
    assert seen_level["counts changed, equality level"] > 0


def test_a_move_too_small_to_print_is_reported_as_a_move() -> None:
    """Depth is 1 / (1 + L / 8), so one more link on a long chain rounds to 0.000."""
    seen: Counter[bool] = Counter()

    @hegel_test(test_cases=25)
    def run(tc: hegel.TestCase) -> None:
        length = tc.draw(gs.integers(30, 160))
        nodes = [f"m{i:03}" for i in range(length + 2)]
        edges = [(nodes[i], nodes[i + 1]) for i in range(length)]
        report = find_simulate(
            to_digraph(nodes, edges), add=[(nodes[length], nodes[length + 1])], remove=[]
        )
        delta = 1 / (1 + (length + 1) / 8) - 1 / (1 + length / 8)
        reason = {u.axis: u.reason for u in report.unmoved_axes}.get("depth")
        if round(delta, 3) == 0:
            assert reason == f"it did move, by {delta:+.1e}, which rounds to 0.000"
        else:
            assert reason is None
        seen[round(delta, 3) == 0] += 1

    run()
    assert seen[True] and seen[False], seen
