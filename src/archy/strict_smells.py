"""The opt-in `--strict-smells` part of the `archy diff --strict` verdict (#1511).

A gained function smell is a report by default and never changes the exit code:
measured on this repository (#872, 2026-12-18), 9 of 13 findings gained over 60
commits sat exactly at their limit, so an always-on gate would have failed 13% of
commits. The flag turns
each gained smell into a `StrictFinding` of kind `smell`, so `strict.passed` is false.
Removing a `# archy: disable=` directive exposes an existing finding the same way
(#1613), so that also counts.

Nothing is netted against `cleared`: a repair that swaps one finding for another is
still a new finding. A pair labelled "possibly moved" still counts, because that
label claims no identity.

When the smells could not be compared (an older or findings-only baseline, other
thresholds) there is nothing to count. The verdict then keeps what the other gates
decided and says so in `smells_unchecked`, never reading as "no new smell".

archy:owns        with_smell_findings
archy:mirrored-by with_smell_findings -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

from archy.ratchet import StrictFinding, StrictVerdict
from archy.smell_compare import SmellDiff

NO_SMELL_COMPARISON = "--strict-smells checked nothing: the smells were not compared ({why})"


def with_smell_findings(verdict: StrictVerdict, smells: SmellDiff | None) -> StrictVerdict:
    """`verdict` with one finding per gained smell, or the reason none could be counted."""
    verdict = verdict.model_copy(update={"smells_gated": True})
    if verdict.refused is not None:
        return verdict
    if smells is None or not smells.compared:
        why = "no smell data" if smells is None else smells.not_compared
        return verdict.model_copy(update={"smells_unchecked": NO_SMELL_COMPARISON.format(why=why)})
    exposed = tuple(f for f in (*smells.gained, *smells.newly_unsuppressed))
    found = tuple(
        StrictFinding(
            kind="smell",
            modules=(),
            edges=(),
            detail=f"{f.path}:{f.line} {f.function}: {f.reason}",
        )
        for f in exposed
    )
    return verdict.model_copy(update={"findings": (*verdict.findings, *found)})
