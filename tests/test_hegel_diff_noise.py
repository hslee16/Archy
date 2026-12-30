"""The diff summary leaves score changes that print as 0.000 out of its lists (#1717)."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs
import networkx as nx

from archy.cycles import Cycle
from archy.diff_models import (
    CycleSetDiff,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.diff_summary import summarize_diff
from tests.hegel_support import hegel_test

# The documented limit, written out so a changed constant is noticed.
LIMIT = 0.0005
# What binary rounding may add to a change that is exactly the limit (#1750).
REACH = LIMIT + 1e-9
AXES = ("modularity", "acyclicity", "depth", "equality", "complexity")

_EDGES = [
    sign * value
    for sign in (1, -1)
    for value in (LIMIT, math.nextafter(LIMIT, 1), math.nextafter(REACH, 1), 1e-9)
]
_DELTAS = gs.one_of(
    gs.sampled_from([0.0, *_EDGES]),
    gs.floats(-0.002, 0.002),
    gs.floats(-1.0, 1.0),
)
_CYCLE = Cycle(modules=("a", "b"), edges=())


def _summary(deltas: dict[str, float], new_cycle: bool):
    diff = SimpleNamespace(
        score_delta=ScoreDelta(overall=0.0, **deltas),
        added_imports_note=None,
        baseline_empty=False,
        cycles=CycleSetDiff(added=(_CYCLE,) if new_cycle else ()),
        violations=ViolationSetDiff(),
        sdp_violations=SdpViolationSetDiff(),
        required_violations=ReachViolationSetDiff(),
        smells=None,
    )
    return summarize_diff(diff, nx.DiGraph([("a", "b"), ("b", "a")]), top_n=20)


def _listed(items, kind: str) -> set[str]:
    return {i.description.split()[0] for i in items if i.kind == kind}


def _shapes(deltas: dict[str, float], new_cycle: bool) -> set[str]:
    reached = _value_shapes(deltas.values())
    if new_cycle:
        reached |= _cycle_shapes(deltas["depth"])
    return {shape for shape, hit in reached.items() if hit}


def _value_shapes(values) -> dict[str, bool]:
    return {
        "noise up": any(0 < d <= REACH for d in values),
        "noise down": any(-REACH <= d < 0 for d in values),
        "exactly the limit": any(abs(d) == LIMIT for d in values),
        "listed up": any(d > REACH for d in values),
        "listed down": any(d < -REACH for d in values),
    }


def _cycle_shapes(depth: float) -> dict[str, bool]:
    return {
        "new cycle, depth noise": 0 < depth <= REACH,
        "new cycle, depth rose": depth > REACH,
    }


def _check_lists(summary, deltas: dict[str, float]) -> None:
    drops = _listed(summary.top_regressions, "score_component_drop")
    gains = _listed(summary.top_improvements, "score_component_gain")
    assert drops == {a for a, d in deltas.items() if d < -REACH}
    assert gains == {a for a, d in deltas.items() if d > REACH}
    printed = {f"{deltas[axis]:+.3f}" for axis in drops | gains}
    assert not printed & {"+0.000", "-0.000"}


def test_only_changes_beyond_the_noise_limit_are_listed() -> None:
    seen: set[str] = set()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        deltas = {axis: tc.draw(_DELTAS) for axis in AXES}
        new_cycle = tc.draw(gs.booleans())
        summary = _summary(deltas, new_cycle)
        _check_lists(summary, deltas)

        # A depth gain beside a new cycle is flagged as possibly not a gain (#1057).
        flagged = [i for i in summary.top_improvements if "not a real gain" in i.description]
        assert len(flagged) == (1 if new_cycle and deltas["depth"] > REACH else 0)

        # Noise reads exactly like no change at all, headline included.
        quiet = {a: d if abs(d) > REACH else 0.0 for a, d in deltas.items()}
        assert summary == _summary(quiet, new_cycle)
        seen.update(_shapes(deltas, new_cycle))

    run()
    assert seen == {
        "noise up",
        "noise down",
        "exactly the limit",
        "listed up",
        "listed down",
        "new cycle, depth noise",
        "new cycle, depth rose",
    }
