"""`simulate`'s reasons for unmoved axes (#1724), rebuilt from brute-force graph facts.

Modularity's value is read from the report: recomputing greedy communities here
would only be the same networkx call again.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations, combinations_with_replacement
from typing import NamedTuple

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


class Delta(NamedTuple):
    """A graph and what a simulated delta did to it, all worked out by the test."""

    nodes: list[str]
    before: list[tuple[str, str]]
    after: list[tuple[str, str]]
    added: list[tuple[str, str]]
    removed: list[tuple[str, str]]


def _removed_part(d: Delta, longest: int) -> str:
    if longest in [longest_through(d.nodes, d.before, e) for e in d.removed]:
        return (
            "a removed import was on a longest chain, but the new graph still has "
            f"a chain of {_links(longest)}"
        )
    return f"no removed import was on a longest chain ({_links(longest)})"


def _added_part(d: Delta, longest: int) -> str:
    found = [longest_through(d.nodes, d.after, e) for e in d.added]
    through = [t for t in found if t is not None]
    if not through:
        return "every added import is inside a cycle, which depth counts as one step"
    if max(through) == longest:
        return (
            f"an added import is on a chain of {_links(longest)}, "
            "as long as the longest and no longer"
        )
    return (
        f"the longest chain through an added import has {_links(max(through))}, "
        f"short of the longest ({longest})"
    )


def _depth_reason(d: Delta) -> str:
    longest = depth(d.nodes, d.after)
    if longest == 0:
        return "the longest import chain has 0 links, before and after"
    parts = [_removed_part(d, longest)] if d.removed else []
    parts += [_added_part(d, longest)] if d.added else []
    return "; ".join(parts)


def _acyclicity_reason(d: Delta) -> str | None:
    old, new = in_cycles(d.nodes, d.before), in_cycles(d.nodes, d.after)
    if old != new:
        same_count = f"{len(old)} module(s) are in cycles before and after, but not the same ones"
        return same_count if len(old) == len(new) else None
    if not old:
        return "no module is in a cycle, before or after"
    return f"the set of modules in cycles is the same before and after ({len(old)})"


def _equality_reason(d: Delta) -> str | None:
    old, new = _out_counts(d.nodes, d.before), _out_counts(d.nodes, d.after)
    if old == new:
        return "every module imports as many other modules as it did before"
    if sorted(old.values()) == sorted(new.values()):
        return (
            "import counts moved between modules, but the list of counts across modules is the same"
        )
    return None


def _axis_values(nodes, edges) -> dict[str, float]:
    return {
        "acyclicity": 1 - len(in_cycles(nodes, edges)) / len(nodes),
        "depth": 1 / (1 + depth(nodes, edges) / 8),
        "equality": _equality(list(_out_counts(nodes, edges).values())),
        "complexity": 0.0,
    }


def _reason(d: Delta, axis: str, delta: float) -> str | None:
    """The first rule that applies, in the order simulate_why documents."""
    if not d.added and not d.removed:
        return "the delta changes no import edge of the graph"
    if abs(delta) > 1e-12:
        return f"it did move, by {delta:+.1e}, which rounds to 0.000"
    if axis == "complexity":
        return (
            "it is computed from the branches inside functions, "
            "which adding or removing imports does not change"
        )
    if axis == "acyclicity":
        return _acyclicity_reason(d)
    if all(a == b for a, b in (*d.added, *d.removed)):
        return "only self-imports changed, which this axis ignores"
    explain = {"depth": _depth_reason, "equality": _equality_reason}.get(axis)
    return explain(d) if explain else None


def _expected(d: Delta, modularity_delta: float) -> dict[str, str]:
    old, new = _axis_values(d.nodes, d.before), _axis_values(d.nodes, d.after)
    deltas = {axis: new[axis] - old[axis] for axis in old}
    deltas["modularity"] = modularity_delta
    reasons = {
        axis: _reason(d, axis, delta) for axis, delta in deltas.items() if round(delta, 3) == 0
    }
    return {axis: reason for axis, reason in reasons.items() if reason}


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


def _some(tc: hegel.TestCase, edges: list, *, max_size: int = 3) -> list:
    if not edges:
        return []
    return tc.draw(gs.lists(gs.sampled_from(edges), max_size=max_size, unique=True))


def _one(tc: hegel.TestCase, edges: list) -> list:
    return [tc.draw(gs.sampled_from(edges))] if edges else []


def _no_op(tc, nodes, edges, absent):
    return _one(tc, edges), _one(tc, absent)


def _self_import(tc, nodes, edges, absent):
    node = tc.draw(gs.sampled_from(nodes))
    loop = [(node, node)]
    return ([], loop) if (node, node) in edges else (loop, [])


def _retarget(tc, nodes, edges, absent):
    """One module swaps one import for another."""
    gone = _one(tc, edges)
    return _one(tc, [e for e in absent if e[0] != e[1] and [e[0]] == [g[0] for g in gone]]), gone


def _shift(tc, nodes, edges, absent):
    """One import leaves a module and another module gains one."""
    gone = _one(tc, edges)
    return _one(tc, [e for e in absent if e[0] != e[1] and [e[0]] != [g[0] for g in gone]]), gone


def _random(tc, nodes, edges, absent):
    return _some(tc, absent), _some(tc, edges)


@hegel.composite
def deltas(tc: hegel.TestCase):
    """A graph and an edge delta on it, `(nodes, edges, add, remove)`."""
    nodes, edges = tc.draw(digraphs(min_nodes=2, max_nodes=6, self_loops=True))
    if tc.draw(gs.booleans()):  # sparse graphs, where chains are long and cycles rare
        edges = _some(tc, edges, max_size=6)
    absent = [(a, b) for a in nodes for b in nodes if (a, b) not in edges]
    kind = tc.draw(gs.sampled_from([_random, _retarget, _shift, _self_import, _no_op]))
    add, remove = kind(tc, nodes, edges, absent)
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


def _applied(nodes, edges, add, remove) -> Delta:
    added = [e for e in add if e not in edges]
    removed = [e for e in remove if e in edges]
    after = [e for e in edges if e not in removed] + added
    return Delta(nodes, edges, after, added, removed)


def _level_but_different(d: Delta) -> bool:
    """Whether the list of import counts changed while equality did not."""
    old, new = (sorted(_out_counts(d.nodes, e).values()) for e in (d.before, d.after))
    return old != new and _equality(old) == _equality(new)


def test_the_reasons_match_the_graph_facts() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=600)
    def run(tc: hegel.TestCase) -> None:
        nodes, edges, add, remove = tc.draw(gs.one_of(deltas(), rebalances()))
        report = find_simulate(to_digraph(nodes, edges), add=add, remove=remove)
        d = _applied(nodes, edges, add, remove)
        actual = {u.axis: u.reason for u in report.unmoved_axes}
        assert actual == _expected(d, report.score_delta.modularity)
        seen["level"] += _level_but_different(d)
        seen.update(piece for reason in actual.values() for piece in _REASONS if piece in reason)

    run()
    assert set(+seen) == {*_REASONS, "level"}, seen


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
