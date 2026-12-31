"""Markdown report and axis-independence gate for `bench/run.py`.

archy:owns        axis_correlations, moderate_pairs, pearson, redundant_pairs,
                  render_report
archy:mirrored-by pearson -> bench.call_weighted_modularity, bench.dsm, bench.run,
                  bench.typehint_coverage
"""

from __future__ import annotations

import math
from itertools import combinations

AXES = ["modularity", "acyclicity", "depth", "equality", "complexity"]
# OECD redundancy threshold (issue #177), and the floor of the watched band.
REDUNDANT = 0.7
MODERATE = 0.5


def pearson(xs: list[float], ys: list[float]) -> float:
    m = len(xs)
    if m < 2:
        return float("nan")
    mx = sum(xs) / m
    my = sum(ys) / m
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return float("nan")
    return num / (dx * dy)


def axis_correlations(rows: list[dict]) -> list[tuple[str, float]]:
    """Pearson r of every pair of score axes across the projects."""
    return [
        (f"{a} ↔ {b}", pearson([r[a] for r in rows], [r[b] for r in rows]))
        for a, b in combinations(AXES, 2)
    ]


def redundant_pairs(corrs: list[tuple[str, float]]) -> list[tuple[str, float]]:
    return [(p, r) for p, r in corrs if abs(r) > REDUNDANT]


def moderate_pairs(corrs: list[tuple[str, float]]) -> list[tuple[str, float]]:
    return [(p, r) for p, r in corrs if MODERATE <= abs(r) <= REDUNDANT]


def _header(today: str, vulture: bool) -> list[str]:
    cmd = "uv run --with networkx --with pyyaml python bench/run.py"
    if vulture:
        cmd += " --vulture"
    return [
        "# Benchmark results",
        "",
        f"Output of `{cmd}`.",
        f"SHAs pinned in `bench/projects.yaml`. Captured {today}.",
        "",
    ]


def _score_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("## Score table")
    out.append("")
    cols = [
        "name",
        "sha",
        "modules",
        "edges",
        "overall",
        "modularity",
        "acyclicity",
        "depth",
        "equality",
        "complexity",
    ]
    out.append("| " + " | ".join(cols) + " |")
    rule = ["---" if c in {"name", "sha"} else "---:" for c in cols]
    out.append("| " + " | ".join(rule) + " |")
    for r in rows:
        cells = [
            r["name"],
            f"`{r['sha']}`",
            str(r["modules"]),
            str(r["edges"]),
            f"{r['overall']:.3f}",
            f"{r['modularity']:.3f}",
            f"{r['acyclicity']:.3f}",
            f"{r['depth']:.3f}",
            f"{r['equality']:.3f}",
            f"{r['complexity']:.3f}",
        ]
        out.append("| " + " | ".join(cells) + " |")
    return out


def _axis_table(corrs: list[tuple[str, float]]) -> list[str]:
    out: list[str] = []
    out.append("")
    out.append("## Pairwise Pearson correlations")
    out.append("")
    out.append("| pair | r |")
    out.append("| --- | ---: |")
    out.extend(f"| {pair} | {r:+.3f} |" for pair, r in corrs)
    return out


def _call_graph_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    out.append("## Call-graph diagnostics")
    out.append("")
    out.append(
        "`coverage` = call_edges / import_edges: the fraction of import edges that "
        "carry at least one resolved call. Static call resolution is partial (dynamic "
        "dispatch, decorators, and re-exports are not followed), so the call-graph "
        "diagnostics below are computed on this fraction, not the whole import graph."
    )
    out.append("")
    out.append(
        "| project | sha | modules | edges | call_edges | coverage | total_calls | calls/edge |"
    )
    out.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in rows:
        coverage = r["call_edge_count"] / r["edges"] if r["edges"] else 0.0
        out.append(
            f"| {r['name']} | `{r['sha']}` | {r['modules']} | {r['edges']} | "
            f"{r['call_edge_count']} | {coverage:.1%} | {r['total_calls']} | "
            f"{r['calls_per_edge']:.2f} |"
        )
    return out


def _call_density_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    cols2 = {a: [r[a] for r in rows] for a in AXES}
    pc = [r["propagation_cost"] for r in rows]
    cpe = [r["calls_per_edge"] for r in rows]
    out.append("## Call-density orthogonality to existing axes")
    out.append("")
    out.append("Pearson correlation of `calls_per_edge` against each axis + propagation cost.")
    out.append("Values below `|r| = 0.7` are below the OECD redundancy threshold.")
    out.append("")
    out.append("| signal | r vs calls/edge |")
    out.append("| --- | ---: |")
    for a in AXES:
        out.append(f"| {a} | {pearson(cols2[a], cpe):+.3f} |")
    out.append(f"| propagation_cost | {pearson(pc, cpe):+.3f} |")
    return out


def _cc_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    out.append("## Cyclomatic complexity diagnostics")
    out.append("")
    out.append("| project | sha | functions | cc_mean | cc_max |")
    out.append("| --- | --- | ---: | ---: | ---: |")
    for r in rows:
        out.append(
            f"| {r['name']} | `{r['sha']}` | {r['function_count']:,} | "
            f"{r['cc_mean']:.2f} | {r['cc_max']} |"
        )
    return out


def _cc_orthogonality_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    cols2 = {a: [r[a] for r in rows] for a in AXES}
    pc = [r["propagation_cost"] for r in rows]
    cpe = [r["calls_per_edge"] for r in rows]
    out.append("## CC orthogonality to existing axes")
    out.append("")
    out.append("Pearson correlation of `cc_mean` against each axis + the two prior diagnostics.")
    out.append("Values below `|r| = 0.7` are below the OECD redundancy threshold.")
    out.append("")
    cm = [r["cc_mean"] for r in rows]
    out.append("| signal | r vs cc_mean |")
    out.append("| --- | ---: |")
    for a in AXES:
        if a == "complexity":
            # cc_mean is what the complexity axis is computed from, so the
            # correlation is mechanical (cc_mean=1 -> complexity=1, monotone
            # decreasing). Skip to avoid the misleading near-1.0 row.
            continue
        out.append(f"| {a} | {pearson(cols2[a], cm):+.3f} |")
    out.append(f"| propagation_cost | {pearson(pc, cm):+.3f} |")
    out.append(f"| calls_per_edge | {pearson(cpe, cm):+.3f} |")
    return out


def _weighted_q_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    cols2 = {a: [r[a] for r in rows] for a in AXES}
    out.append("## Call-weighted modularity diagnostic (v0.21)")
    out.append("")
    out.append(
        "Per-project unweighted vs call-weighted raw Newman Q. The gap "
        "(weighted - unweighted) is the load-bearing signal; see "
        "`docs/research/CALL_WEIGHTED_Q_EMPIRICS.md`."
    )
    out.append("")
    out.append("| project | sha | unweighted Q | weighted Q | gap |")
    out.append("| --- | --- | ---: | ---: | ---: |")
    for r in rows:
        gap = r["raw_modularity_weighted"] - r["raw_modularity"]
        out.append(
            f"| {r['name']} | `{r['sha']}` | "
            f"{r['raw_modularity']:+.3f} | "
            f"{r['raw_modularity_weighted']:+.3f} | "
            f"{gap:+.3f} |"
        )

    out.append("")
    out.append("Pearson correlation of normalized weighted Q against the existing axes.")
    out.append("Lower absolute values indicate stronger orthogonality.")
    out.append("")
    # Normalize raw Q the same way the unweighted axis does, so cross-axis
    # comparison is on the same [0, 1] scale.
    qw_norm = [max(0.0, min(1.0, (r["raw_modularity_weighted"] + 0.5) / 1.5)) for r in rows]
    out.append("| signal | r vs weighted Q (normalized) |")
    out.append("| --- | ---: |")
    for a in AXES:
        out.append(f"| {a} | {pearson(cols2[a], qw_norm):+.3f} |")
    return out


def _vulture_table(rows: list[dict]) -> list[str]:
    out: list[str] = []
    out.append("")
    out.append("## Vulture findings")
    out.append("")
    out.append("| project | sha | LOC | vulture @60% | vulture @90% |")
    out.append("| --- | --- | ---: | ---: | ---: |")
    # Vulture findings scale with project size, so LOC ordering is more
    # informative for this table than the score-derived sort above.
    for r in sorted(rows, key=lambda r: -r["loc"]):
        out.append(
            f"| {r['name']} | `{r['sha']}` | {r['loc']:,} | "
            f"{r.get('vulture_60', '?')} | {r.get('vulture_90', '?')} |"
        )
    return out


def _pair_bullets(pairs: list[tuple[str, float]]) -> list[str]:
    return [f"- `{p}`: `{r:+.3f}`" for p, r in pairs]


def _verdict_lines(corrs: list[tuple[str, float]]) -> list[str]:
    redundant = redundant_pairs(corrs)
    if not redundant:
        return [
            f"**PASS**: all {len(corrs)} axis pairs are below the OECD "
            f"redundancy threshold `|r| = 0.7`."
        ]
    headline = (
        f"**FAIL**: {len(redundant)} axis pair(s) exceed the OECD redundancy threshold `|r| > 0.7`:"
    )
    return [headline, *_pair_bullets(redundant)]


def _moderate_lines(corrs: list[tuple[str, float]]) -> list[str]:
    moderate = moderate_pairs(corrs)
    if not moderate:
        return []
    return [
        "",
        "Moderate coupling (`0.5 <= |r| <= 0.7`), acceptable but watched:",
        *_pair_bullets(moderate),
    ]


def _gate_section(corrs: list[tuple[str, float]]) -> list[str]:
    # Falsification gate (issue #177). The bench's load-bearing claim is that the
    # five axes are non-redundant: every inter-axis |r| stays below the OECD
    # redundancy threshold (0.7). Make that claim FAIL loudly instead of silently
    # passing if a future formula change pushes a pair into redundancy, and WARN on
    # the moderate band so the two known depth pairs stay visible rather than buried.
    return [
        "",
        "## Axis-independence gate",
        "",
        *_verdict_lines(corrs),
        *_moderate_lines(corrs),
        "",
    ]


def render_report(rows: list[dict], *, today: str, vulture: bool) -> str:
    """The whole results.md text for `rows`, which the caller has already sorted."""
    corrs = axis_correlations(rows)
    lines = _header(today, vulture)
    lines += _score_table(rows)
    lines += _axis_table(corrs)
    lines += _call_graph_table(rows)
    lines += _call_density_table(rows)
    lines += _cc_table(rows)
    lines += _cc_orthogonality_table(rows)
    lines += _weighted_q_table(rows)
    if vulture:
        lines += _vulture_table(rows)
    lines += _gate_section(corrs)
    return "\n".join(lines) + "\n"
