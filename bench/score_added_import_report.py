"""Judge the ledgers of `bench/score_added_import.py` and write the result.

uv run python bench/score_added_import_report.py

archy:owns        axis_gates, concentration_passes, edit_gates, flatten, main,
                  project_summary, render, ships, summarise, verdicts_of,
                  with_trivial_functions
"""

from __future__ import annotations

import json
import pickle
import statistics
import sys
from pathlib import Path

import score_added_import as study  # ty: ignore[unresolved-import]  (a sibling script)
from _common import load_manifest  # ty: ignore[unresolved-import]

from archy.score import compute_complexity

RESULT = (
    Path(__file__).resolve().parent.parent / "docs" / "research" / "SCORE_ADDED_IMPORT_RESULT.md"
)
RISE = 0.0005
ANY_RISE = 1e-9
TRIVIAL_FUNCTIONS = 10
CANDIDATES = ("today", "C", "E")
GATES = ("G1", "G1b", "G2", "G3", "G4", "G5", "G6")


def flatten(modules: dict[str, list[int]]) -> list[int]:
    return [v for name in sorted(modules) for v in modules[name]]


def with_trivial_functions(values: list[int]) -> list[int]:
    """G1b's padding. Only the pooled values are scored, so which module does not matter."""
    return values + [1] * TRIVIAL_FUNCTIONS if values else values


def project_summary(rows: list[dict], modules: dict[str, list[int]]) -> dict:
    """Everything the gates need from one project."""
    by_gate: dict[str, list[dict]] = {"base": [], "g1": [], "g2": [], "g3": []}
    for row in rows:
        by_gate[row["gate"]].append(row)
    base = by_gate["base"][0]
    values = flatten(modules)
    padded = with_trivial_functions(values)
    eq_c = study.function_equality(values)
    after = dict(base, cpx=compute_complexity(sum(padded) / max(len(padded), 1), len(padded)))
    summary: dict = {"eq_c": eq_c, "base": base, "edits": len(by_gate["g1"])}
    for c in CANDIDATES:
        start = study.overall(base, c, eq_c)
        summary[c] = {
            "overall": start,
            "g1": sum(study.overall(r, c, eq_c) - start > RISE for r in by_gate["g1"]),
            "g1b": study.overall(after, c, study.function_equality(padded)) - start,
            "g2": study.overall(by_gate["g2"][0], c, eq_c) - start,
            "g3": sum(study.overall(r, c, eq_c) - start > ANY_RISE for r in by_gate["g3"]),
            "removals": len(by_gate["g3"]),
        }
    return summary


def concentration_passes() -> bool:
    """G5 for C: 20 functions, total complexity 40, spread against concentrated."""
    return study.function_equality([21] + [1] * 19) < study.function_equality([2] * 20)


def _removal_share(rows: list[dict]) -> float:
    return sum(r["g3"] for r in rows) / max(sum(r["removals"] for r in rows), 1)


def edit_gates(projects: dict[str, dict], candidate: str) -> dict[str, tuple[str, bool]]:
    """`gate -> (measured value, passed)` for the gates both candidates face."""
    rows = [p[candidate] for p in projects.values()]
    today = [p["today"] for p in projects.values()]
    rate = sum(r["g1"] for r in rows) / sum(p["edits"] for p in projects.values())
    padding = statistics.median(r["g1b"] for r in rows)
    padding_today = statistics.median(r["g1b"] for r in today)
    lowest = min(r["g2"] for r in rows)
    real, real_today = _removal_share(rows), _removal_share(today)
    return {
        "G1": (f"{rate:.2%}", rate <= 0.05),
        "G1b": (f"{padding:+.4f} (today {padding_today:+.4f})", padding <= padding_today + 0.001),
        "G2": (f"lowest {lowest:+.4f}", lowest >= -0.001),
        "G3": (f"{real:.1%} (today {real_today:.1%})", real >= real_today - 0.05),
    }


def _g2_rises(projects: dict[str, dict], candidate: str) -> str:
    rises = [p[candidate]["g2"] for p in projects.values() if p[candidate]["g2"] > ANY_RISE]
    return f"{candidate}: {len(rises)} projects, largest {max(rises, default=0.0):+.4f}"


def axis_gates(projects: dict[str, dict]) -> dict[str, tuple[str, bool]]:
    """The gates on C's new axis."""
    new = [p["eq_c"] for p in projects.values()]
    pearson = {
        axis: statistics.correlation(new, [p["base"][axis] for p in projects.values()])
        for axis in study.AXES
    }
    worst = max(pearson, key=lambda axis: abs(pearson[axis]))
    spread = max(new) - min(new)
    return {
        "G4": (f"r = {pearson[worst]:+.2f} with {worst}", abs(pearson[worst]) < 0.7),
        "G5": ("fixture", concentration_passes()),
        "G6": (f"range {spread:.3f}", spread >= 0.2),
    }


def _cell(result: tuple[str, bool] | None) -> str:
    if result is None:
        return "n/a"
    value, passed = result
    return f"{value}: {'pass' if passed else '**FAIL**'}"


def _project_line(name: str, project: dict) -> str:
    rises = " / ".join(str(project[c]["g1"]) for c in CANDIDATES)
    scores = " / ".join(f"{project[c]['overall']:.3f}" for c in CANDIDATES)
    return f"| {name} | {project['edits']} | {rises} | {scores} |"


def verdicts_of(projects: dict[str, dict]) -> dict[str, dict[str, tuple[str, bool]]]:
    c = edit_gates(projects, "C") | axis_gates(projects)
    return {"C": c, "E": edit_gates(projects, "E")}


def ships(verdicts: dict[str, dict[str, tuple[str, bool]]]) -> str:
    """The first candidate, C before E, that passes every gate applying to it."""
    for candidate, gates in verdicts.items():
        if all(passed for _, passed in gates.values()):
            return candidate
    return "nothing"


def _gate_line(gate: str, verdicts: dict[str, dict[str, tuple[str, bool]]]) -> str:
    return f"| {gate} | {_cell(verdicts['C'].get(gate))} | {_cell(verdicts['E'].get(gate))} |"


RUN_NOTES = (
    "## How the run went",
    "",
    "The script changed after the first start, before any score was read: review",
    "made G3 count self-importing modules as cycles and made the ledger survive a",
    "torn row, and the run was restarted. It was restarted again with a faster",
    "merge loop (since moved to `archy.communities`) and one read of the graph's size in",
    "`renumbered`. Neither changes a value: 227 saved rows recomputed with the",
    "faster loop matched exactly. Rows already measured were kept.",
)


def _today_rate(projects: dict[str, dict]) -> str:
    rises = sum(p["today"]["g1"] for p in projects.values())
    total = sum(p["edits"] for p in projects.values())
    return f"Today's score rises on {rises:,} of them ({rises / total:.2%})."


def render(projects: dict[str, dict]) -> str:
    verdicts = verdicts_of(projects)
    lines = [
        "# Result: a score that an unneeded import does not improve (#2092)",
        "",
        "Generated by `bench/score_added_import_report.py`, judged against",
        "[the pre-registration](SCORE_ADDED_IMPORT_PREREG.md).",
        "",
        f"**Ships: {ships(verdicts)}.** {len(projects)} projects,"
        f" {sum(p['edits'] for p in projects.values()):,} added imports.",
        _today_rate(projects),
        "",
        "G0 passes for C by construction (the fixture has no functions) and does not",
        "apply to E. A is disqualified by G5. G3 is pooled over projects, as G1 is.",
        "C reads the functions archy's scan counts, so `.pyi` stubs are left out, as",
        "they are from the complexity axis.",
        "",
        "G2 does not gate rises. An added empty module raised `overall` under "
        f"{_g2_rises(projects, 'C')}; {_g2_rises(projects, 'E')}.",
        "",
        "| Gate | C | E |",
        "|---|---|---|",
        *(_gate_line(gate, verdicts) for gate in GATES),
        "",
        *RUN_NOTES,
        "",
        "## Per project",
        "",
        "Added imports that raise `overall`, and the base score, under each.",
        "",
        "| Project | imports | rises today / C / E | overall today / C / E |",
        "|---|---|---|---|",
        *(_project_line(name, project) for name, project in sorted(projects.items())),
    ]
    return "\n".join(lines) + "\n"


def summarise(graph_path: Path) -> dict | None:
    """One project's summary, or None while its run is unfinished."""
    name = graph_path.stem
    ledger = study.ledger_of(name)
    planned = study.planned_edits(pickle.loads(graph_path.read_bytes()))
    rows = [ledger.get(edit[0]) for edit in planned]
    if None in rows:
        return None
    modules = json.loads((study.LEDGERS / f"{name}.meta.json").read_text())
    return project_summary(rows, modules)


def main() -> int:
    projects = {}
    for name in (project["name"] for project in load_manifest()):
        graph_path = study.GRAPHS / f"{name}.pkl"
        summary = summarise(graph_path) if graph_path.exists() else None
        if summary is None:
            print(f"{name} is not finished; run it first", file=sys.stderr)
            return 1
        projects[name] = summary
    RESULT.write_text(render(projects))
    print(RESULT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
