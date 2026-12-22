#!/usr/bin/env python
"""Per-smell agreement of the shipped `archy health` detectors with `cs review` (#1338, #1339).

Protocol: ``docs/research/BUMPY_ROAD_PREREG.md``. `cs review` is run once per project and
its findings are kept in the ledger; ``--report`` then measures whatever ``archy`` is
importable against them, so the same `cs` run compares two versions of the detectors
(point ``PYTHONPATH`` at another checkout's ``src``).

Usage:
    uv run python bench/health_parity.py --ledger LEDGER.jsonl
    uv run python bench/health_parity.py --ledger LEDGER.jsonl --report

archy:owns        collect, main, report
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

from health_repro import _append, _cs_version, _resolve, _source_files, spearman

from archy.health import file_findings
from archy.health_models import SMELL_COMPLEX_METHOD, SMELLS

BUMPY = "Bumpy Road Ahead"
OVERALL = "Overall Code Complexity"
MIN_FUNCTIONS = 7  # cs: no Overall Code Complexity below this, whatever the mean
MEAN_ABOVE = 4
PILOT = ("archy", "click", "requests")
PER_PROJECT_SECONDS = 45 * 60
# `cs` category -> the archy smell its findings are compared with.
AS_SMELL = {**{s: s for s in (*SMELLS, BUMPY)}, "Complex Method": SMELL_COMPLEX_METHOD}
AS_SMELL["Brain Method"] = SMELL_COMPLEX_METHOD
MEASURED = (*SMELLS, BUMPY, OVERALL)

Keys = set[tuple[str, str, int]]


def _review(files: list[Path]) -> list[dict]:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write("\n".join(str(f) for f in files))
        listing = Path(fh.name)
    try:
        proc = subprocess.run(
            ["cs", "review", "--file-list", str(listing), "--output-format", "json"],
            capture_output=True,
            text=True,
            timeout=PER_PROJECT_SECONDS,
            check=False,
        )
    finally:
        listing.unlink()
    out = proc.stdout
    return json.loads(out[out.index("[") :])


def collect(ledger: Path, only: list[str]) -> None:
    """Append one row of `cs` findings per project not already recorded as ok."""
    from _common import CloneFailure, checkout_pin, load_manifest

    done = {r["project"] for r in _rows(ledger) if r.get("status") == "ok"}
    for proj in load_manifest():
        name = proj["name"]
        if name in done or name in PILOT or (only and name not in only):
            continue
        root = checkout_pin(proj)
        if isinstance(root, CloneFailure):
            _append(ledger, {"project": name, "status": "error", "reason": root.reason})
            continue
        try:
            row = {"project": name, "status": "ok", "root": str(root), "cs": _cs_version()}
            row["review"] = _review(_source_files(root))
        except (subprocess.SubprocessError, ValueError) as exc:
            row = {"project": name, "status": "error", "reason": repr(exc)[:300]}
        _append(ledger, row)
        print(name, row["status"], flush=True)


def _rows(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    rows = []
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a row torn by a crash; the project is retried
    return rows


def _overall(tree: ast.Module) -> bool:
    from archy.health_cc import module_complexity

    count, mean = module_complexity(tree)
    return count >= MIN_FUNCTIONS and mean > MEAN_ABOVE


def _bumps(source: str, path: str) -> Keys:
    from archy.health_bumps import bumpy_road_bumps
    from archy.health_walk import module_functions

    return {
        (path, fn.name, fn.lineno)
        for _, fn, _ in module_functions(ast.parse(source))
        if bumpy_road_bumps(fn) >= 2
    }


def _archy_side(source: str, path: str) -> dict[str, Keys]:
    found = file_findings(source, path)
    flags: dict[str, Keys] = {s: set() for s in MEASURED}
    for f in (*found.kept, *found.suppressed):
        if f.smell in SMELLS:  # `cs` reads no archy directive, so suppressed ones count
            flags[f.smell].add((path, f.function.rsplit(".", 1)[-1], f.line))
    try:
        flags[BUMPY] = _bumps(source, path)
        flags[OVERALL] = {(path, "", 0)} if _overall(ast.parse(source)) else set()
    except ImportError:
        pass  # a version without these detectors
    return flags


def _cs_side(entry: dict, path: str, source: str) -> dict[str, Keys]:
    """`cs`'s findings as the same keys; one that resolves to no function still counts."""
    table = [
        (n.name, n.lineno, n.end_lineno or n.lineno)
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    flags: dict[str, Keys] = {s: set() for s in MEASURED}
    for issue in entry.get("review", []):
        category = issue["category"]
        if category == OVERALL:
            flags[OVERALL].add((path, "", 0))
        if category not in AS_SMELL:
            continue
        for f in issue.get("functions", []):
            qualified, _, tail = f["title"].partition(":")
            name = qualified.rsplit(".", 1)[-1]
            start = f.get("start-line")
            key = _resolve(table, name, start, int(tail) if tail.isdigit() else None)
            flags[AS_SMELL[category]].add((path, *(key or (name, start or 0))))
    return flags


def _measure_project(row: dict) -> tuple[dict, list[tuple[int, float]], int, int]:
    """(per smell [archy, cs, both], (smell count, score) per file, files, dropped)."""
    totals = {s: [0, 0, 0] for s in MEASURED}
    pairs: list[tuple[int, float]] = []
    files = dropped = 0
    for entry in row["review"]:
        full = Path(entry["path"])
        path = str(full.relative_to(row["root"]) if full.is_absolute() else full)
        try:
            source = (Path(row["root"]) / path).read_text(encoding="utf-8")
            if entry.get("score") is None:
                raise ValueError("cs gave no score")
            mine = _archy_side(source, path)
            theirs = _cs_side(entry, path, source)
        except (OSError, SyntaxError, ValueError):
            dropped += 1
            continue
        files += 1
        for smell in MEASURED:
            a, b = mine[smell], theirs[smell]
            for i, n in enumerate((len(a), len(b), len(a & b))):
                totals[smell][i] += n
        pairs.append((sum(len(mine[s]) for s in MEASURED), entry["score"]))
    return totals, pairs, files, dropped


def _index(counts: Iterable[int]) -> str:
    a, b, both = counts
    j = both / (a + b - both) if a + b else None
    return f"archy {a:6}  cs {b:6}  both {both:6}  jaccard {'n/a' if j is None else f'{j:.3f}'}"


def report(ledger: Path, per_project: bool) -> str:
    pooled = {s: [0, 0, 0] for s in MEASURED}
    xs: list[int] = []
    ys: list[float] = []
    lines: list[str] = []
    files = dropped = projects = 0
    latest = {r["project"]: r for r in _rows(ledger)}
    for name, row in latest.items():
        if row["status"] != "ok":
            lines.append(f"not measured: {name}: {row['reason']}")
            continue
        totals, pairs, n, lost = _measure_project(row)
        projects, files, dropped = projects + 1, files + n, dropped + lost
        for smell in MEASURED:
            pooled[smell] = [x + y for x, y in zip(pooled[smell], totals[smell], strict=True)]
            if per_project:
                lines.append(f"  {name:20} {smell:34} {_index(totals[smell])}")
        xs += [x for x, _ in pairs]
        ys += [y for _, y in pairs]
    lines.append(f"projects {projects}  files {files}  dropped {dropped}")
    lines += [f"{s:34} {_index(pooled[s])}" for s in MEASURED]
    lines.append(f"file-level spearman (archy findings vs cs score): {spearman(xs, ys)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--per-project", action="store_true")
    args = ap.parse_args(argv)
    if args.report:
        print(report(args.ledger, args.per_project))
    else:
        collect(args.ledger, args.only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
