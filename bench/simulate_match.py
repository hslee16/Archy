"""Whether a `SimulateReport` equals the real diff: the comparison both halves of
`bench/simulate_oracle.py` use, with the sampling they share.

archy:owns        importable, matches_diff, real_back_edges, stride
archy:mirrored-by importable -> bench.simulate_moves, bench.simulate_oracle,
                  matches_diff -> bench.simulate_moves, bench.simulate_oracle,
                  stride -> bench.simulate_moves, bench.simulate_oracle
"""

from __future__ import annotations

from archy.dsm import build_dsm, diff_dsm
from archy.reach import compute_propagation_cost


def stride(seq, n: int) -> list:
    """Up to `n` of `seq`, evenly spaced."""
    seq = list(seq)
    if len(seq) <= n:
        return seq
    step = len(seq) / n
    return [seq[int(i * step)] for i in range(n)]


def importable(qualname: str) -> bool:
    return all(seg.isidentifier() for seg in qualname.split("."))


def real_back_edges(before, after) -> set[tuple[str, str]]:
    after_dsm = build_dsm(after, group_by="topological")
    diff = diff_dsm(build_dsm(before, group_by="topological"), after_dsm)
    ordering = after_dsm.ordering
    return {(ordering[c.row], ordering[c.col]) for c in diff.new_back_edges}


def _cycle_keys(cd):
    # Compare both the module SET and the EDGE set of each cycle. Comparing only
    # modules would miss a simulate/real disagreement about which edges close the
    # loop. Edges are keyed by (source, target) and not `lines`: a synthetic
    # simulate edge carries `lines=()`, so a line comparison would always diverge
    # on a hypothetical edge even when the topology is identical.
    def key(c):
        return (frozenset(c.modules), frozenset((e.source, e.target) for e in c.edges))

    return (
        frozenset(key(c) for c in cd.added),
        frozenset(key(c) for c in cd.grown),
        frozenset(key(c) for c in cd.resolved),
    )


def _violation_keys(vd):
    def key(v):
        return (v.rule.from_layer, v.rule.to_layer, v.source, v.target)

    return (frozenset(key(v) for v in vd.added), frozenset(key(v) for v in vd.resolved))


def _sdp_keys(sd):
    # Compare the instability magnitudes, not just the endpoints: simulate
    # predicting the right (source, target) pair but the wrong instability gap
    # would otherwise pass. Rounded to guard float-repr noise; on a clean sample
    # the topologies are identical, so the values match exactly.
    def key(v):
        return (v.source, v.target, round(v.source_instability, 6), round(v.target_instability, 6))

    return (
        frozenset(key(v) for v in sd.added),
        frozenset(key(v) for v in sd.resolved),
    )


def matches_diff(sim, real, g0, g1) -> bool:
    """Compare the report's findings and deltas against the real diff.

    Skipped, of `SimulateReport`'s fields: `applied` (an echo of the input),
    `summary` (a function of the others), `required_violations`, `unmoved_axes`
    and `unparsed_files`. `new_back_edges` and `propagation_cost` have no
    `DiffReport` counterpart, so they are recomputed from the two real graphs.
    """
    sim_back = {(e.source, e.target) for e in sim.new_back_edges}
    return (
        _cycle_keys(sim.cycles) == _cycle_keys(real.cycles)
        and _violation_keys(sim.violations) == _violation_keys(real.violations)
        and _sdp_keys(sim.sdp_violations) == _sdp_keys(real.sdp_violations)
        and sim.score_delta == real.score_delta
        and sim_back == real_back_edges(g0, g1)
        and abs(sim.propagation_cost.before - compute_propagation_cost(g0)[0]) < 1e-12
        and abs(sim.propagation_cost.after - compute_propagation_cost(g1)[0]) < 1e-12
    )
