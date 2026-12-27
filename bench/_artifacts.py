"""Refuse a bench result that looks like a harness artifact (#1542).

Each `bench/*_precision.py`, `*_sweep.py` and `*_run.py` calls `refuse_artifacts`
before it writes or prints its result, or is listed in `EXEMPT` with the reason.
`tests/test_bench_artifacts.py` checks that every such file does one of the two.

A check that does not apply is passed as `None` or `{}` at the call site, with the
reason there. Pass only metrics that are expected to differ between projects: a
configured cap (`TOP_K`) or a count that is rightly 0 everywhere is not one.

archy:owns        refuse_artifacts
archy:gates       non-zero exit (hardcoded)
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence

# "More than three projects": three can agree by chance.
MAX_IDENTICAL = 3

EXEMPT: dict[str, str] = {
    "diff_duplicates_precision.py": (
        "writes no result: it only runs its own canary or analyzes one checkout for "
        "diff_duplicates_run.py"
    ),
    "greenfield_run.py": (
        "one task, so no per-project metric, and no canary; --report already refuses "
        "to score before the pre-registered N"
    ),
    "mutmut_run.py": (
        "not a study and writes no result file; a module can rightly yield no mutants"
    ),
    "q1b_run.py": (
        "no canary; p_B = 0 in every repository is a pre-registered outcome, and zero "
        "measurable runs is already reported as undefined"
    ),
}


def refuse_artifacts(
    *,
    units: int,
    canary_fired: int | None,
    per_project: Mapping[str, Sequence[Hashable]],
) -> None:
    """Exit non-zero, naming every reason, if the result must not be written.

    `per_project` maps a metric name to its value in each project.
    """
    reasons = []
    if units == 0:
        reasons.append("the unit count is zero")
    if canary_fired == 0:
        reasons.append("the canary fired zero times")
    for metric, values in per_project.items():
        if len(values) > MAX_IDENTICAL and len(set(values)) == 1:
            reasons.append(f"{metric} is {values[0]!r} in all {len(values)} projects")
    if reasons:
        raise SystemExit(
            "refusing to write a result (artifact until explained): " + "; ".join(reasons)
        )
