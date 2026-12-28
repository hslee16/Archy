"""Judge the gates of docs/research/DEPTH_CYCLES_PREREG.md and write the result.

Reads what `bench/depth_cycles.py` left on disk, so it can be rerun alone by the
`run` stage once every unit is done.

archy:owns        decide, g0, g8, graph_of, judge, write_report
"""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx  # type: ignore[import-untyped]
from depth_cycles_candidates import (
    FOUND_CHAIN,
    RECORDED_DEPTH,
    depth_score,
    pearson,
    realisable,
    recalibrated_midpoint,
    size_weighted,
    spearman,
)

OTHER_AXES = ("modularity", "acyclicity", "equality", "complexity")
# Deviations and reading, written by hand once the numbers were in.
NOTES = Path(__file__).with_name("depth_cycles_notes.md")
CHAIN = "a>b b>c c>d"


def graph_of(edges: str) -> nx.DiGraph:
    return nx.DiGraph([tuple(edge.split(">")) for edge in edges.split()])


# (what it does, before, after): the value must not fall.
CLOSING = [("closing a chain into a cycle", CHAIN, f"{CHAIN} d>a")]
# (what it does, before, after): the value must rise.
LENGTHENING = [
    ("a longer chain outside a cycle", CHAIN, f"{CHAIN} d>e"),
    ("a longer tail after a cycle", "x>p p>q q>r r>p r>y", "x>p p>q q>r r>p r>y y>z"),
    ("a longer route inside a cycle", "x>p p>q q>r r>p r>y", "x>p p>q q>s s>r r>p r>y"),
    (
        "a longer route round a cycle that has a shortcut",
        "x>p p>q q>r r>p p>r r>y",
        "x>p p>s s>q q>r r>p p>r r>y",
    ),
]
SHORTCUT = LENGTHENING[-1][0]
# G8: the report before, with a longer chain, and with a cycle added.
LEGIBLE = (CHAIN, f"{CHAIN} d>e", f"{CHAIN} c>a")


def _value(candidate: str, graph: nx.DiGraph) -> int:
    return (size_weighted if candidate == "A" else realisable)(graph).value


def _parts(candidate: str, graph: nx.DiGraph) -> tuple[int, int]:
    """(links between components, links inside them), as the candidate reports."""
    if candidate == "A":
        result = size_weighted(graph)
        between = len(result.components) - 1
        return between, result.value - between
    real = realisable(graph)
    return real.between, real.inside


def g0(candidate: str) -> dict[str, tuple[int, int, bool]]:
    out = {}
    for what, before, after in CLOSING + LENGTHENING:
        old, new = _value(candidate, graph_of(before)), _value(candidate, graph_of(after))
        closing = (what, before, after) in CLOSING
        out[what] = (old, new, new >= old if closing else new > old)
    return out


def g8(candidate: str) -> bool:
    base, longer, cycle = (_parts(candidate, graph_of(g)) for g in LEGIBLE)
    says_chain = longer[0] > base[0] and longer[1] == base[1]
    says_cycle = cycle[1] > base[1]
    return says_chain and says_cycle


def _read(state: Path, name: str) -> dict | None:
    path = state / name
    return json.loads(path.read_text()) if path.exists() else None


def _mark(ok: bool | None) -> str:
    return "not measured" if ok is None else ("pass" if ok else "**FAIL**")


def _seeded_runs(state: Path) -> list[dict] | None:
    """The G1 run under each hash seed, or None while any is still missing."""
    read = (_read(state, f"g1.{seed}.json") for seed in (1, 2, 3))
    runs = [run for run in read if run]
    return runs if len(runs) == 3 else None


def _deterministic(state: Path, scans: dict, value: str) -> bool | None:
    runs = _seeded_runs(state)
    if runs is None:
        return None
    # A run made before a project could be scanned lacks it: unknown, not a failure.
    if any(n not in r for r in runs for n in scans):
        return None
    return all(len({r[n][value] for r in runs} | {s[value]}) == 1 for n, s in scans.items())


def _edits(state: Path, scans: dict, value: str) -> dict:
    found = {n: _read(state, f"g2.{value}.{n}.json") for n in scans}
    done = {n: e for n, e in found.items() if e}
    rose = {n: sum(part["rose"] for part in e.values()) for n, e in done.items()}
    return {
        "tried": sum(part["tried"] for e in done.values() for part in e.values()),
        "rose": sum(rose.values()),
        "projects": sorted(n for n, count in rose.items() if count),
        "unmeasured": sorted(set(scans) - set(done)),
    }


def _never_rose(edits: dict) -> bool | None:
    """One rise fails the gate; none, with projects missing, proves nothing."""
    if edits["rose"]:
        return False
    return None if edits["unmeasured"] else True


def _against_found(scans: dict, value: str) -> dict:
    # numpy has no recorded chain: its `max_depth` is the least the column could hold.
    ratios = {n: s[value] / FOUND_CHAIN.get(n, max(s["max_depth"], 1)) for n, s in scans.items()}
    return {
        "over": {n: ratio for n, ratio in ratios.items() if ratio > 3},
        "worst": max(ratios.items(), key=lambda kv: kv[1]),
    }


def _overall(axes: dict, depth: float) -> float:
    product = axes["modularity"] * axes["acyclicity"] * depth * axes["equality"]
    return (product * axes["complexity"]) ** 0.2


def _correlations(scans: dict, chosen: dict[str, float]) -> dict[str, float]:
    """Pearson's r of the depth score with each other axis."""
    depth = [chosen[n] for n in scans]
    return {axis: pearson(depth, [s["axes"][axis] for s in scans.values()]) for axis in OTHER_AXES}


def _on_the_corpus(scans: dict, chosen: dict[str, float]) -> tuple[dict, dict]:
    """G5 to G7 for a candidate whose depth scores are `chosen`."""
    overall = {n: _overall(s["axes"], chosen[n]) for n, s in scans.items()}
    rho = spearman([s["overall"] for s in scans.values()], [overall[n] for n in scans])
    correlations = _correlations(scans, chosen)
    low = sorted(n for n in scans if chosen[n] < 0.05)
    detail = {"g5": rho, "g6": correlations, "g7": low, "overall": overall}
    gates = {
        "G5": rho >= 0.90,
        "G6": all(abs(r) < 0.70 for r in correlations.values()),
        "G7": len(low) <= 0.10 * len(scans),
    }
    return gates, detail


def _candidate(
    state: Path, scans: dict, candidate: str, chosen: dict[str, float] | None
) -> tuple[dict, dict]:
    """The gates of one candidate; `chosen` is None for C, which scores nothing."""
    value = "B" if candidate == "C" else candidate[0]
    detail: dict = {"g0": g0(value), "g3": _against_found(scans, value)}
    detail["g4"] = timed = _read(state, f"g4.{value}.json")
    listable = value == "A" or all(s["B_is_chain"] for s in scans.values())
    gates: dict[str, bool | None] = {
        "G0": all(ok for *_, ok in detail["g0"].values()),
        "G1": _deterministic(state, scans, value),
        "G3": listable and not detail["g3"]["over"],
        "G4": None if timed is None else timed["median"] <= 2.0,
        "G8": g8(value),
    }
    if chosen is not None:
        detail["g2"] = _edits(state, scans, value)
        gates["G2"] = _never_rose(detail["g2"])
        corpus_gates, corpus_detail = _on_the_corpus(scans, chosen)
        gates |= corpus_gates
        detail |= corpus_detail
    return gates, detail


def _depth_scores(scans: dict) -> tuple[float, dict[str, dict[str, float]]]:
    """A2's midpoint, and each scoring candidate's depth score per project."""
    midpoint = recalibrated_midpoint(
        [s["max_depth"] for s in scans.values()], [s["A"] for s in scans.values()]
    )
    return midpoint, {
        "A": {n: depth_score(s["A"]) for n, s in scans.items()},
        "A2": {n: depth_score(s["A"], midpoint) for n, s in scans.items()},
        "B": {n: depth_score(s["B"]) for n, s in scans.items()},
    }


def judge(state: Path, names: list[str]) -> dict:
    scans = {n: s for n in names if (s := _read(state, f"{n}.scan.json"))}
    midpoint, scores = _depth_scores(scans)
    judged = {c: _candidate(state, scans, c, scores.get(c)) for c in ("A", "A2", "B", "C")}
    return {
        "scans": scans,
        "midpoint": midpoint,
        "gates": {c: gates for c, (gates, _) in judged.items()},
        "detail": {c: detail for c, (_, detail) in judged.items()},
    }


def decide(gates: dict[str, dict]) -> str:
    passing = [c for c in ("A", "A2", "B") if all(v is True for v in gates[c].values())]
    if passing:
        return f"adopt one of {', '.join(passing)} (highest G5)"
    needed = ("G0", "G1", "G3", "G4", "G8")
    if all(gates["C"][g] is True for g in needed):
        return "the score does not change; C ships"
    return "nothing ships: the score does not change and C does not ship"


def _gate_table(gates: dict) -> list[str]:
    lines = ["## Gates", "", "| Gate | A | A2 | B | C |", "|---|---|---|---|---|"]
    for gate in ("G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"):
        cells = [
            _mark(gates[c][gate]) if gate in gates[c] else "not required"
            for c in ("A", "A2", "B", "C")
        ]
        lines.append(f"| {gate} | {' | '.join(cells)} |")
    return lines


def _fixture_table(detail: dict) -> list[str]:
    lines = ["## G0, fixtures (value before, value after)", ""]
    lines += ["| Fixture | A | B |", "|---|---|---|"]
    for what in detail["A"]["g0"]:
        cells = [
            f"{old} to {new}, {_mark(ok)}"
            for old, new, ok in (detail[c]["g0"][what] for c in ("A", "B"))
        ]
        lines.append(f"| {what} | {' | '.join(cells)} |")
    return lines


def _rise_list(state: Path, scans: dict, detail: dict) -> list[str]:
    lines = ["## G2, imports that raised the depth score", ""]
    for candidate in ("A", "A2", "B"):
        g2 = detail[candidate]["g2"]
        missing = g2["unmeasured"]
        lines.append(
            f"- {candidate}: {g2['rose']} of {g2['tried']} imports, on "
            f"{len(g2['projects'])} projects ({', '.join(g2['projects']) or 'none'})"
            + (f"; not measured: {', '.join(missing)}" if missing else "")
            + "."
        )
    now = _edits(state, scans, "today")
    lines.append(
        f"- For comparison, today's axis (not a candidate): {now['rose']} of {now['tried']} "
        f"imports, on {len(now['projects'])} projects. Its back imports are those along A's "
        "heaviest path."
    )
    return lines


def _ratios_and_times(detail: dict) -> list[str]:
    lines = ["## G3, value over found chain (limit 3)", ""]
    for candidate, key in (("A and A2", "A"), ("B and C", "B")):
        g3 = detail[key]["g3"]
        over = ", ".join(f"{n} {r:.1f}" for n, r in sorted(g3["over"].items())) or "none"
        name, ratio = g3["worst"]
        lines.append(f"- {candidate}: over the limit: {over}. Worst: {name} {ratio:.2f}.")
    lines += ["", "## G4, seconds on the generated graph (limit 2)", ""]
    for key in ("A", "B"):
        if timed := detail[key]["g4"]:
            runs = ", ".join(f"{s:.2f}" for s in timed["seconds"])
            lines.append(
                f"- {key}: median {timed['median']:.2f} ({runs}); value {timed['value']}, "
                f"{timed['modules']} modules, {timed['imports']} imports, largest cycle "
                f"{timed['largest_cycle']}."
            )
    return lines


def _corpus_table(detail: dict) -> list[str]:
    lines = [
        "## G5 to G7",
        "",
        "| | Spearman of `overall` | r with modularity | acyclicity | equality | complexity |"
        " projects below 0.05 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for candidate in ("A", "A2", "B"):
        d = detail[candidate]
        r = " | ".join(f"{d['g6'][axis]:+.2f}" for axis in OTHER_AXES)
        low = f"{len(d['g7'])}: {', '.join(d['g7']) or 'none'}"
        lines.append(f"| {candidate} | {d['g5']:.3f} | {r} | {low} |")
    return lines


def _project_table(scans: dict, detail: dict) -> list[str]:
    lines = [
        "## Per project",
        "",
        "| project | modules | `max_depth` | found | A | B | largest cycle | `overall` today |"
        " A | A2 | B |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in sorted(scans.items(), key=lambda kv: (kv[1]["B"], kv[0])):
        overall = " | ".join(f"{detail[c]['overall'][name]:.3f}" for c in ("A", "A2", "B"))
        lines.append(
            f"| {name} | {s['modules']} | {s['max_depth']} | {FOUND_CHAIN.get(name, '-')} | "
            f"{s['A']} | {s['B']} | {s['largest_cycle']} | {s['overall']:.3f} | {overall} |"
        )
    drift = [
        f"{n} {RECORDED_DEPTH[n]} to {s['max_depth']}"
        for n, s in scans.items()
        if n in RECORDED_DEPTH and RECORDED_DEPTH[n] != s["max_depth"]
    ]
    changed = ", ".join(drift) or "none"
    return [*lines, "", f"`max_depth` differing from the column recorded in #2083: {changed}."]


def write_report(state: Path, result: Path, names: list[str], machine: str) -> None:
    judged = judge(state, names)
    scans, gates, detail = judged["scans"], judged["gates"], judged["detail"]
    heading = [
        "# Depth through cycles: result (#2083)",
        "",
        "Judged by [`DEPTH_CYCLES_PREREG.md`](DEPTH_CYCLES_PREREG.md), produced by",
        "`uv run python bench/depth_cycles.py run`.",
        "",
        f"**Decision, by the fixed rule: {decide(gates)}.**",
        "",
        f"Corpus: {len(scans)} of {len(names)} projects measured. Machine: {machine}.",
        f"A2's recalibrated midpoint: {judged['midpoint']:.2f}.",
    ]
    sections = [
        heading,
        _gate_table(gates),
        _fixture_table(detail),
        _rise_list(state, scans, detail),
        _ratios_and_times(detail),
        _corpus_table(detail),
        _project_table(scans, detail),
        [NOTES.read_text().rstrip()],
    ]
    result.write_text("\n\n".join("\n".join(section) for section in sections) + "\n")
