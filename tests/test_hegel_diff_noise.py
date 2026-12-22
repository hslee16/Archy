"""The diff summary leaves score changes that print as 0.000 out of its lists (#1717)."""

from __future__ import annotations

import math
from collections import Counter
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
AXES = ("modularity", "acyclicity", "depth", "equality", "complexity")

_EDGES = [
    sign * value
    for sign in (1, -1)
    for value in (LIMIT, math.nextafter(LIMIT, 1), math.nextafter(LIMIT, 0), 1e-9)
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
        cycles=CycleSetDiff(added=(_CYCLE,) if new_cycle else ()),
        violations=ViolationSetDiff(),
        sdp_violations=SdpViolationSetDiff(),
        required_violations=ReachViolationSetDiff(),
        smells=None,
    )
    return summarize_diff(diff, nx.DiGraph([("a", "b"), ("b", "a")]), top_n=20)


def _listed(items, kind: str) -> set[str]:
    return {i.description.split()[0] for i in items if i.kind == kind}


def test_only_changes_beyond_the_noise_limit_are_listed() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        deltas = {axis: tc.draw(_DELTAS) for axis in AXES}
        new_cycle = tc.draw(gs.booleans())
        summary = _summary(deltas, new_cycle)

        drops = _listed(summary.top_regressions, "score_component_drop")
        gains = _listed(summary.top_improvements, "score_component_gain")
        assert drops == {a for a, d in deltas.items() if d < -LIMIT}
        assert gains == {a for a, d in deltas.items() if d > LIMIT}
        # A depth gain beside a new cycle is flagged as possibly not a gain (#1057).
        flagged = [i for i in summary.top_improvements if "not a real gain" in i.description]
        assert len(flagged) == (1 if new_cycle and deltas["depth"] > LIMIT else 0)
        for axis in drops | gains:
            assert f"{deltas[axis]:+.3f}" not in ("+0.000", "-0.000")

        # Noise reads exactly like no change at all, headline included.
        quiet = {a: d if abs(d) > LIMIT else 0.0 for a, d in deltas.items()}
        assert summary == _summary(quiet, new_cycle)

        for delta in deltas.values():
            seen["noise up"] += 0 < delta <= LIMIT
            seen["noise down"] += -LIMIT <= delta < 0
            seen["exactly the limit"] += abs(delta) == LIMIT
            seen["listed up"] += delta > LIMIT
            seen["listed down"] += delta < -LIMIT
        seen["new cycle, depth noise"] += new_cycle and 0 < deltas["depth"] <= LIMIT
        seen["new cycle, depth rose"] += new_cycle and deltas["depth"] > LIMIT

    run()
    for shape in (
        "noise up",
        "noise down",
        "exactly the limit",
        "listed up",
        "listed down",
        "new cycle, depth noise",
        "new cycle, depth rose",
    ):
        assert seen[shape] > 0, (shape, seen)
