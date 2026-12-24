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
from archy.health_models import SMELL_COMPLEX_METHOD

BUMPY = "Bumpy Road Ahead"
OVERALL = "Overall Code Complexity"
PILOT = ("archy", "click", "requests")
PER_PROJECT_SECONDS = 45 * 60
MEASURED = (
    "Excess Number of Function Arguments",
    "Large Method",
    "Deep, Nested Complexity",
    "Complex Conditional",
    SMELL_COMPLEX_METHOD,
    BUMPY,
    OVERALL,
)
# `cs` category -> the archy smell its findings are compared with.
AS_SMELL = {s: s for s in MEASURED}
AS_SMELL["Complex Method"] = AS_SMELL["Brain Method"] = SMELL_COMPLEX_METHOD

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
    from _common import load_manifest

    done = {r["project"] for r in _rows(ledger) if r.get("status") == "ok"}
    for proj in load_manifest():
        if _wanted(proj["name"], done, only):
            row = _collect_project(proj)
            _append(ledger, row)
            print(row["project"], row["status"], flush=True)


def _wanted(name: str, done: set[str], only: list[str]) -> bool:
    if name in done or name in PILOT:
        return False
    return not only or name in only


def _collect_project(proj: dict) -> dict:
    from _common import CloneFailure, checkout_pin

    name = proj["name"]
    root = checkout_pin(proj)
    if isinstance(root, CloneFailure):
        return {"project": name, "status": "error", "reason": root.reason}
    try:
        row = {"project": name, "status": "ok", "root": str(root), "cs": _cs_version()}
        row["review"] = _review(_source_files(root))
    except (subprocess.SubprocessError, ValueError) as exc:
        return {"project": name, "status": "error", "reason": repr(exc)[:300]}
    return row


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


def _archy_side(source: str, path: str) -> dict[str, Keys]:
    found = file_findings(source, path)
    flags: dict[str, Keys] = {s: set() for s in MEASURED}
    for f in (*found.kept, *found.suppressed):  # `cs` reads no archy directive
        if f.smell == OVERALL:
            flags[f.smell].add((path, "", 0))
        else:
            flags[f.smell].add((path, f.function.rsplit(".", 1)[-1], f.line))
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
        elif category in AS_SMELL:
            found = (_cs_key(f, path, table) for f in issue.get("functions", []))
            flags[AS_SMELL[category]].update(found)
    return flags


def _cs_key(finding: dict, path: str, table: list[tuple[str, int, int]]) -> tuple[str, str, int]:
    qualified, _, tail = finding["title"].partition(":")
    name = qualified.rsplit(".", 1)[-1]
    start = finding.get("start-line")
    key = _resolve(table, name, start, int(tail) if tail.isdigit() else None)
    return (path, *(key or (name, start or 0)))


class _Tally:
    """The counts pooled over the files measured so far."""

    def __init__(self) -> None:
        self.totals = {s: [0, 0, 0] for s in MEASURED}  # archy, cs, both
        self.pairs: list[tuple[int, float]] = []  # (archy findings, cs score) per file
        self.dropped = 0

    def add_file(self, root: Path, entry: dict) -> None:
        full = Path(entry["path"])
        path = str(full.relative_to(root) if full.is_absolute() else full)
        try:
            source = (root / path).read_text(encoding="utf-8")
            if entry.get("score") is None:
                raise ValueError("cs gave no score")
            mine = _archy_side(source, path)
            theirs = _cs_side(entry, path, source)
        except (OSError, SyntaxError, ValueError):
            self.dropped += 1
            return
        for smell in MEASURED:
            a, b = mine[smell], theirs[smell]
            self.add(smell, (len(a), len(b), len(a & b)))
        self.pairs.append((sum(len(mine[s]) for s in MEASURED), entry["score"]))

    def add(self, smell: str, counts: Iterable[int]) -> None:
        self.totals[smell] = [x + y for x, y in zip(self.totals[smell], counts, strict=True)]

    def merge(self, other: _Tally) -> None:
        for smell, counts in other.totals.items():
            self.add(smell, counts)
        self.pairs += other.pairs
        self.dropped += other.dropped


def _measure_project(row: dict) -> _Tally:
    tally = _Tally()
    for entry in row["review"]:
        tally.add_file(Path(row["root"]), entry)
    return tally


def _index(counts: Iterable[int]) -> str:
    a, b, both = counts
    j = both / (a + b - both) if a + b else None
    return f"archy {a:6}  cs {b:6}  both {both:6}  jaccard {'n/a' if j is None else f'{j:.3f}'}"


def _project_lines(name: str, tally: _Tally) -> list[str]:
    return [f"  {name:20} {s:34} {_index(tally.totals[s])}" for s in MEASURED]


def report(ledger: Path, per_project: bool) -> str:
    pooled = _Tally()
    lines: list[str] = []
    projects = 0
    latest = {r["project"]: r for r in _rows(ledger)}
    for name, row in latest.items():
        if row["status"] != "ok":
            lines.append(f"not measured: {name}: {row['reason']}")
            continue
        tally = _measure_project(row)
        projects += 1
        pooled.merge(tally)
        lines += _project_lines(name, tally) if per_project else []
    xs = [x for x, _ in pooled.pairs]
    ys = [y for _, y in pooled.pairs]
    lines.append(f"projects {projects}  files {len(xs)}  dropped {pooled.dropped}")
    lines += [f"{s:34} {_index(pooled.totals[s])}" for s in MEASURED]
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
