"""Records and reporting for the agent-footprint bench (#259).

One `FootprintRecord` per agent run, the paired statistics over them, and the
published results table. Agent-free: everything here reads rows already paid for.

archy:owns        FootprintRecord, drift_spearman, load_records, results_table,
                  sign_test_p, summarize
"""

from __future__ import annotations

import json
import statistics
from math import comb
from pathlib import Path

from footprint_transcript import footprint_tokens
from pydantic import BaseModel, ConfigDict


class FootprintRecord(BaseModel):
    """One agent run's full footprint row: parsed transcript + run context."""

    model_config = ConfigDict(frozen=True)

    variant: str
    run_index: int
    model: str
    input_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    output_tokens: int
    num_turns: int
    distinct_files_touched: int
    file_revisitations: int
    pre_edit_reads: int
    pre_edit_distinct_files: int
    pre_edit_input_tokens: int
    made_edit: bool
    # None only on rows written before #302; new runs always populate these.
    canonical_distinct_files_touched: int | None = None
    canonical_pre_edit_distinct_files: int | None = None
    canonical_file_revisitations: int | None = None
    brief_tokens: int  # realized archy-brief size charged to this arm (0 for A)
    duration_ms: int
    total_cost_usd: float
    task_completed: bool
    test_regression: bool
    # Recorded per row so "0 regressions" is falsifiable from the artifact alone:
    # `test_regression` is forced False when the variant's own baseline was red,
    # so without this field a disabled gate is indistinguishable from a passing one.
    baseline_failed: bool = False

    @property
    def footprint_tokens(self) -> int:
        return footprint_tokens(self.input_tokens, self.output_tokens)


def _paired_deltas(records: list[FootprintRecord], metric: str) -> list[float]:
    """Per-run treatment-minus-A deltas for one metric, matched on run_index.

    "A" is always the control; the treatment is whichever other variant is
    present ("B" for the refactor study section 3, "C" for the #289 injection
    study section 14). A run_index missing either side is skipped.
    """
    by_run: dict[int, dict[str, FootprintRecord]] = {}
    for r in records:
        by_run.setdefault(r.run_index, {})[r.variant] = r
    deltas = []
    for pair in by_run.values():
        if "A" not in pair:
            continue
        treatment = next((v for v in ("B", "C") if v in pair), None)
        if treatment is None:
            continue
        deltas.append(float(getattr(pair[treatment], metric)) - float(getattr(pair["A"], metric)))
    return deltas


def sign_test_p(deltas: list[float]) -> float:
    """Two-sided exact binomial sign test on the non-tied paired deltas.

    Ties carry no directional information, so they leave `n` rather than being
    split: with 8 non-tied of 10, a 0-8 split is 2 * C(8,0)/2**8 = 0.0078.
    """
    pos = sum(1 for d in deltas if d > 0)
    neg = sum(1 for d in deltas if d < 0)
    n = pos + neg
    if n == 0:
        return 1.0
    k = min(pos, neg)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n)


def _variant_values(records: list[FootprintRecord], metric: str, variant: str) -> list[float]:
    """Every run's value for one metric on one variant, paired runs only."""
    paired = _paired_run_indices(records)
    return [
        float(getattr(r, metric)) for r in records if r.variant == variant and r.run_index in paired
    ]


def _treatment_values(records: list[FootprintRecord], metric: str) -> list[float]:
    """Same, for whichever non-control arm is present ("B" or "C")."""
    treatment = next((v for v in ("B", "C") if any(r.variant == v for r in records)), "B")
    return _variant_values(records, metric, treatment)


def _paired_run_indices(records: list[FootprintRecord]) -> set[int]:
    """Run indices that have both a control and a treatment row.

    Per-variant medians must be computed over the same pairs the deltas use, or a
    half-finished pair would shift one arm's median but not the other's.
    """
    by_run: dict[int, set[str]] = {}
    for r in records:
        by_run.setdefault(r.run_index, set()).add(r.variant)
    return {i for i, vs in by_run.items() if "A" in vs and ("B" in vs or "C" in vs)}


def _tied_ranks(values: list[float]) -> list[float]:
    """Ranks with ties averaged, the standard definition Spearman assumes.

    Ranking tied values ordinally instead (1,2,3 for three equal values) inflates
    the coefficient and makes it depend on tie-break order, so the same data can
    yield different answers. #282 published +0.78 from an ad-hoc ordinal ranking
    where the correct figure is +0.67.
    """
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def drift_spearman(records: list[FootprintRecord], metric: str, variant: str) -> float | None:
    """Tie-corrected Spearman of one variant's metric against `run_index`.

    Position drift is why §8 requires counterbalancing: if one arm's metric trends
    across the run and the other's does not, whichever arm holds a fixed position
    absorbs the trend. Lives here so the diagnostic is reproducible from the
    committed records rather than from a script (§9).
    """
    rows = sorted((r for r in records if r.variant == variant), key=lambda r: r.run_index)
    if len(rows) < 3:
        return None
    values = [float(getattr(r, metric)) for r in rows]
    if len(set(values)) == 1:
        return None  # a flat series has no rank order to correlate
    return statistics.correlation(
        _tied_ranks(values), _tied_ranks([float(r.run_index) for r in rows])
    )


_METRICS = (
    "footprint_tokens",
    "input_tokens",
    "output_tokens",
    "num_turns",
    # The A/B primary (spec section 4), counted over pre-refactor paths for
    # the same reason breadth is: raw path keys favour the split variant.
    "canonical_file_revisitations",
    "file_revisitations",
    # Breadth, counted over pre-refactor paths so a decomposition variant is
    # not penalized for splitting one file into several (spec section 5).
    "canonical_distinct_files_touched",
    "canonical_pre_edit_distinct_files",
    # The raw counts are kept for the descriptive table but are NOT
    # variant-neutral; section 12.7 forbids headlining them.
    "distinct_files_touched",
    "pre_edit_distinct_files",
    # #289 arm-C metrics; `pre_edit_reads` is the metric of record (14.3).
    "pre_edit_reads",
    "pre_edit_input_tokens",
)


def _treatment_arm(records: list[FootprintRecord]) -> str:
    """Which arm is compared against A; refuses a file holding two studies."""
    arms = {r.variant for r in records}
    if "B" in arms and "C" in arms:
        # `_paired_deltas` picks the treatment per run while the medians pick one
        # globally, so a mixed file would blend two studies under one heading.
        raise ValueError("records mix arm B and arm C; summarize one study at a time")
    return next((v for v in ("B", "C") if v in arms), "B")


def _has_metric(records: list[FootprintRecord], metric: str) -> bool:
    # Rows predating #302 carry no canonical counts.
    return not (
        metric.startswith("canonical_") and any(getattr(r, metric) is None for r in records)
    )


def _metric_summary(records: list[FootprintRecord], metric: str, deltas: list[float]) -> dict:
    # "inclusive": the default "exclusive" method extrapolates beyond the data
    # for tiny samples (quantiles([0, 10]) -> [-2.5, 5.0, 12.5]), which would
    # publish an interval wider than every value actually observed.
    quartiles = statistics.quantiles(deltas, n=4, method="inclusive") if len(deltas) >= 2 else None
    return {
        "median_delta": statistics.median(deltas),
        # "lower" = treatment (B/C) spent less than A on this metric.
        "treatment_lower_count": sum(1 for d in deltas if d < 0),
        "treatment_higher_count": sum(1 for d in deltas if d > 0),
        "tie_count": sum(1 for d in deltas if d == 0),
        "sign_p": sign_test_p(deltas),
        # The quartile *bounds* (q1, q3), not their difference: spec section 9
        # asks for an interval around the median, so the pair is what gets
        # published. Named explicitly because "iqr" invites the other reading.
        "iqr_bounds": [quartiles[0], quartiles[2]] if quartiles else None,
        "control_median": statistics.median(_variant_values(records, metric, "A")),
        "treatment_median": statistics.median(_treatment_values(records, metric)),
        "deltas": deltas,
    }


def summarize(records: list[FootprintRecord]) -> dict:
    """Median paired delta, IQR, sign counts and sign-test p per metric (spec 9).

    Everything a published results table needs is emitted here on purpose. The
    #282 writeup was assembled by a separate ad-hoc script, which silently used a
    different `footprint_tokens` definition than the one below and shipped a wrong
    headline; a table computed from any other code path can drift the same way.

    `footprint_tokens` is a property rather than a field, but `getattr` in
    `_paired_deltas` resolves it the same way, so it needs no special case.
    """
    # Which arm is the treatment is emitted, not left implicit: rendering an
    # arm-C summary under a hard-coded "B" heading would mislabel the exact
    # document class this reporting path exists to protect.
    treatment = _treatment_arm(records)
    out: dict = {
        "n_pairs": 0,
        "treatment": treatment,
        "metrics": {},
        "regressions": 0,
        "no_edit_runs": 0,
    }
    for m in _METRICS:
        if not _has_metric(records, m):
            continue
        deltas = _paired_deltas(records, m)
        if not deltas:
            continue
        out["n_pairs"] = len(deltas)
        out["metrics"][m] = _metric_summary(records, m, deltas)
    # Correcting over the metrics tested while publishing a subset is selective
    # reporting, so the divisor is emitted alongside the p-values that need it.
    out["metrics_tested"] = len(out["metrics"])
    out["regressions"] = sum(1 for r in records if r.test_regression)
    # A red baseline silently disables that run's gate, so "regressions: 0" would
    # otherwise read as "nothing broke" when it means "we could not tell".
    out["gate_disabled_runs"] = sum(1 for r in records if r.baseline_failed)
    # A run that never edited: its whole transcript is the pre-edit prefix, so it
    # is reported separately and never folded into the median (spec section 14.3).
    out["no_edit_runs"] = sum(1 for r in records if not r.made_edit)
    out["drift_pre_edit_reads"] = {
        arm: drift_spearman(records, "pre_edit_reads", arm) for arm in ("A", treatment)
    }
    return out


def load_records(path: str | Path) -> list[FootprintRecord]:
    """Read a `records.jsonl` back into rows, for reporting off a finished run."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [FootprintRecord(**json.loads(line)) for line in lines if line.strip()]


def results_table(summary: dict, *, treatment: str | None = None) -> str:
    """The published results table, rendered from `summarize()` output.

    Emitted by the harness so a writeup pastes it rather than recomputing it, and
    carrying the interval spec section 9 requires alongside the median. All tested
    metrics are rendered, never a subset, because the Bonferroni divisor reported
    underneath is the count of what was tested (spec section 9).
    """
    t = treatment or summary.get("treatment", "B")
    # The pre-registered primary differs by study: the A/B refactor study's is
    # `file_revisitations` (spec section 4), arm C's is `pre_edit_reads` (section
    # 14.3). Hardcoding one would let the table nominate whichever metric read
    # better after the fact.
    primary, primary_ref = (
        ("`pre_edit_reads`", "spec section 14.3")
        if t == "C"
        else ("`file_revisitations`", "spec section 4")
    )
    if not summary["metrics"]:
        # Otherwise a truncated or empty run renders an empty-but-publishable
        # table footed by "0 metrics tested", which reads like a finished study.
        return (
            "No paired runs in this record set: nothing to report."
            " (A run that produced no complete A/B pair is not a null result.)"
        )
    return "\n".join(
        [
            *_table_rows(summary, t),
            "",
            *_footnotes(summary, f"{primary} ({primary_ref})"),
            *_drift_note(summary),
        ]
    )


def _table_rows(summary: dict, t: str) -> list[str]:
    lines = [
        f"| metric | A median | {t} median | median delta ({t}-A) | IQR of deltas |"
        f" {t}<A / {t}>A / tie | sign p |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, m in summary["metrics"].items():
        counts = f"{m['treatment_lower_count']} / {m['treatment_higher_count']} / {m['tie_count']}"
        bounds = m.get("iqr_bounds")
        interval = f"[{bounds[0]:+,.1f}, {bounds[1]:+,.1f}]" if bounds else "n/a"
        lines.append(
            f"| {name} | {m['control_median']:,.1f} | {m['treatment_median']:,.1f} |"
            f" {m['median_delta']:+,.1f} | {interval} | {counts} | {m['sign_p']:.3f} |"
        )
    return lines


def _footnotes(summary: dict, primary: str) -> list[str]:
    n = summary.get("metrics_tested", len(summary["metrics"]))
    return [
        f"N={summary['n_pairs']} pairs; {n} metrics tested, so a nominal p must clear"
        f" p x {n} to survive Bonferroni. Regressions: {summary['regressions']};"
        f" runs with the gate disabled by a red baseline: {summary.get('gate_disabled_runs', 0)};"
        f" no-edit runs: {summary['no_edit_runs']}.",
        "",
        "The delta column is the median of the per-pair deltas, not the difference of"
        " the two median columns; with a skewed spread those disagree, and the paired"
        " median is the one the sign test refers to."
        f" Primary metric: {primary}."
        " `input_tokens` is non-cache input only (spec section 5) and is ~2 tokens"
        " per turn under prompt caching, so it is a turn proxy, not a token measure."
        " Breadth: use the `canonical_*` rows, which count pre-refactor paths;"
        " the raw `distinct_files_touched` / `pre_edit_distinct_files` rows are"
        " descriptive only and are biased against a decomposition variant by"
        " construction (spec section 12.7).",
    ]


def _drift_note(summary: dict) -> list[str]:
    drift = {k: v for k, v in summary.get("drift_pre_edit_reads", {}).items() if v is not None}
    if not drift:
        return []
    rendered = ", ".join(f"{arm}={value:+.3f}" for arm, value in drift.items())
    return [
        "",
        "Position drift, tie-corrected Spearman of `pre_edit_reads` vs run index:"
        f" {rendered}. An arm that drifts while the other does not is why"
        " section 8 requires counterbalancing.",
    ]
