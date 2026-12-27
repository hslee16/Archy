#!/usr/bin/env python
"""Can archy reproduce CodeScene's function-level smells? (#870)

The protocol, thresholds and detector definitions are fixed in
``docs/research/HEALTH_REPRODUCIBILITY_PREREG.md``, committed before this script
was run over the corpus. Nothing here may change a threshold; a result that
misses one is written up as a miss.

Two halves:

- :func:`smells_in_source` is the archy side: five detectors over Python's
  ``ast`` (cyclomatic complexity comes from ``archy.complexity``), returning the
  flagged functions keyed by (name, start line).
- :func:`cs_flags` reads ``cs review --output-format json`` and resolves each
  finding to the same (name, start line) key, so the two sides compare as sets.

A project is one unit of work. Each completed unit appends one JSON row to the
ledger in a single write; only ``status == "ok"`` counts as done, so a stalled or
crashed unit is retried on the next run and never scored as agreeing.

Usage:
    uv run python bench/health_repro.py --ledger LEDGER.jsonl --only archy anyio
    uv run python bench/health_repro.py --ledger LEDGER.jsonl --report

archy:owns        MixedInterpreters, cs_cyclomatic, cs_flags, jaccard, main, report,
                  run_project, smells_in_source, spearman
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from archy.complexity import compute_function_complexity

# Thresholds read from `cs rules-config list-thresholds --language python`.
CC_AT_LEAST = 9
MAX_ARGS = 4
MAX_CODE_LINES = 70
NESTING_AT_LEAST = 4
BOOL_OPS_AT_LEAST = 2

ARGS_SMELL = "Excess Number of Function Arguments"
SMELLS = (
    "Complex Method",
    ARGS_SMELL,
    "Large Method",
    "Deep, Nested Complexity",
    "Complex Conditional",
)
# Complex Method under CodeScene's own count (#1160, docs/research/COMPLEX_METHOD_PREREG.md),
# compared with the union of `cs`'s Complex Method and Brain Method lists: `cs` files a
# function that is a Brain Method under that name only.
SMELL_CS_COUNT = "Complex Method (CodeScene count)"
COUNTS = (*SMELLS, SMELL_CS_COUNT)
# `cs` category -> the keys of the flag sets it feeds.
CS_CATEGORIES = {
    **{s: (s,) for s in SMELLS},
    "Complex Method": ("Complex Method", SMELL_CS_COUNT),
    "Brain Method": (SMELL_CS_COUNT,),
}
EXCLUDED_SEGMENTS = {"tests", "test", "docs", "examples", "migrations", "vendor"}
MATCH_WINDOW = 3  # decorators start a function on a different line in the two tools
PER_PROJECT_SECONDS = 30 * 60

# smell -> {(name, start_line), ...}
Flags = dict[str, set[tuple[str, int]]]
Func = ast.FunctionDef | ast.AsyncFunctionDef


def _functions(tree: ast.Module) -> list[tuple[Func, bool]]:
    """Top-level functions and methods of top-level classes, as `cs` sees them.

    Functions nested in other functions are skipped: `cs` did not flag a
    five-parameter nested function in calibration. The flag says whether the
    function is a method.
    """
    found: list[tuple[Func, bool]] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.append((node, False))
        elif isinstance(node, ast.ClassDef):
            found.extend(
                (m, True)
                for m in node.body
                if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)
            )
    return found


_RECEIVERS = {"self", "cls"}


def _parameter_count(fn: Func, *, is_method: bool) -> int:
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    receiver = positional[0].arg if positional else None
    if is_method and receiver in _RECEIVERS:
        positional = positional[1:]
    return len(positional) + len(a.kwonlyargs) + (a.vararg is not None) + (a.kwarg is not None)


def _code_lines(fn: Func, lines: list[str]) -> int:
    """Lines from the `def` to the end that hold code: not blank, not comment-only."""
    span = lines[fn.lineno - 1 : fn.end_lineno]
    return sum(1 for ln in span if ln.strip() and not ln.strip().startswith("#"))


def _is_elif(parent: ast.If, child: ast.AST) -> bool:
    # An `elif` is an `If` that is the sole `orelse` entry and sits at the same
    # column as its parent `if`; `else:` then a nested `if` sits deeper.
    return (
        isinstance(child, ast.If)
        and parent.orelse == [child]
        and child.col_offset == parent.col_offset
    )


_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While)
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _adds_depth(parent: ast.AST, child: ast.AST) -> bool:
    if not isinstance(child, _NESTING):
        return False
    return not (isinstance(parent, ast.If) and _is_elif(parent, child))


def _counts_without_nesting(parent: ast.AST, child: ast.AST) -> bool:
    """One level for this child itself, without deepening what is inside it."""
    if isinstance(child, ast.ExceptHandler):
        return True
    return isinstance(child, ast.IfExp) and isinstance(parent, ast.Assign | ast.Expr)


def _depth(node: ast.AST, current: int = 0) -> int:
    """Deepest nesting (`if`, `for`, `while`, `except`, assign/expr ternary)."""
    deepest = current
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _SCOPES):
            continue
        step = 1 if _adds_depth(node, child) else 0
        if _counts_without_nesting(node, child):
            deepest = max(deepest, current + 1)
        deepest = max(deepest, _depth(child, current + step))
    return deepest


def _bool_ops(expr: ast.AST) -> int:
    return sum(len(n.values) - 1 for n in ast.walk(expr) if isinstance(n, ast.BoolOp))


def _complex_condition(fn: Func) -> bool:
    for n in ast.walk(fn):
        if isinstance(n, ast.If | ast.While) and _bool_ops(n.test) >= BOOL_OPS_AT_LEAST:
            return True
    return False


def cs_cyclomatic(fn: Func) -> int:
    """`cs`'s cyclomatic count under the rule fixed in the pre-registration.

    1, plus each `if` (an `elif` is one) and each `else:` of an `if`, each `for`,
    `while`, `except` clause and `raise`, each `and`/`or` operand after the first, and
    each `for` clause of a comprehension. Nested functions count into the outer one.
    """
    total = 1
    stack: list[ast.AST] = [fn]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            total += _cs_weight(child)
            stack.append(child)
    return total


def _cs_weight(node: ast.AST) -> int:
    if isinstance(node, ast.If):
        # `else:` counts, but an `elif` is the nested `If` and already counted as one.
        has_else = bool(node.orelse) and not (
            len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If)
        )
        return 1 + has_else
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    return isinstance(
        node, (ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Raise, ast.comprehension)
    )


def _is_complex_method(fn: Func, cc: dict[tuple[str, int], int]) -> bool:
    return any(
        v >= CC_AT_LEAST
        for (name, line), v in cc.items()
        if name == fn.name and abs(line - fn.lineno) <= MATCH_WINDOW
    )


def _function_smells(fn: Func, *, is_method: bool, lines: list[str], cc: dict) -> list[str]:
    """The names of the smells one function has."""
    checks = (
        (_is_complex_method(fn, cc), "Complex Method"),
        (_parameter_count(fn, is_method=is_method) > MAX_ARGS, ARGS_SMELL),
        (_code_lines(fn, lines) > MAX_CODE_LINES, "Large Method"),
        (_depth(fn) >= NESTING_AT_LEAST, "Deep, Nested Complexity"),
        (_complex_condition(fn), "Complex Conditional"),
    )
    return [smell for flagged, smell in checks if flagged]


def smells_in_source(source: str) -> Flags:
    """The five smells archy can derive, as {smell: {(name, start_line)}}."""
    tree = ast.parse(source)
    lines = source.splitlines()
    cc = {
        (f.name, f.line): f.cyclomatic for f in compute_function_complexity(source.encode("utf-8"))
    }
    out: Flags = {s: set() for s in COUNTS}
    for fn, is_method in _functions(tree):
        for smell in _function_smells(fn, is_method=is_method, lines=lines, cc=cc):
            out[smell].add((fn.name, fn.lineno))
        if cs_cyclomatic(fn) >= CC_AT_LEAST:
            out[SMELL_CS_COUNT].add((fn.name, fn.lineno))
    return out


def _by_start(same: list[tuple[str, int, int]], start: int | None) -> tuple[str, int] | None:
    near = [(n, s) for n, s, _ in same if start is not None and abs(s - start) <= MATCH_WINDOW]
    return near[0] if near else None


def _by_containing_line(
    same: list[tuple[str, int, int]], inside: int | None
) -> tuple[str, int] | None:
    holds = [(n, s) for n, s, e in same if inside is not None and s <= inside <= e]
    return holds[0] if holds else None


def _resolve(
    table: list[tuple[str, int, int]], name: str, start: int | None, inside: int | None
) -> tuple[str, int] | None:
    """Map a `cs` finding to the (name, start_line) of a function in `table`."""
    same = [row for row in table if row[0] == name]
    return _by_start(same, start) or _by_containing_line(same, inside)


def _finding_key(path: str, tables: dict, finding: dict) -> tuple[str, int] | None:
    qualified, _, tail = finding["title"].partition(":")
    name = qualified.rsplit(".", 1)[-1]  # `cs` titles methods `Class.method`
    inside = int(tail) if tail.isdigit() else None
    return _resolve(tables.get(path, []), name, finding.get("start-line"), inside)


def _cs_findings(entry: dict) -> list[tuple[str, dict]]:
    """(category, function finding) pairs of one file, in the compared categories."""
    return [
        (issue["category"], f)
        for issue in entry.get("review", [])
        if issue["category"] in CS_CATEGORIES
        for f in issue.get("functions", [])
    ]


def cs_flags(cs_review: list[dict], tables: dict[str, list[tuple[str, int, int]]]) -> dict:
    """{path: Flags} from `cs review --output-format json`, plus unresolved findings."""
    flags: dict[str, Flags] = {}
    values: dict[str, dict[str, int]] = {}
    unresolved: list[tuple[str, str, str]] = []
    for entry in cs_review:
        path = entry["path"]
        per_file: Flags = {s: set() for s in COUNTS}
        for category, f in _cs_findings(entry):
            key = _finding_key(path, tables, f)
            if key is None:
                unresolved.append((path, category, f["title"]))
                continue
            for target in CS_CATEGORIES[category]:
                per_file[target].add(key)
            found = re.search(r"cc = (\d+)", f.get("details", ""))
            if category == "Complex Method" and found:
                values.setdefault(path, {})[f"{key[0]}:{key[1]}"] = int(found.group(1))
        flags[path] = per_file
    return {"flags": flags, "unresolved": unresolved, "values": values}


def jaccard(a: set, b: set) -> float | None:
    union = a | b
    return None if not union else len(a & b) / len(union)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rank correlation with average ranks for ties; None if undefined."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return None if den == 0 else num / den


def _function_table(source: str) -> list[tuple[str, int, int]]:
    return [
        (fn.name, fn.lineno, fn.end_lineno or fn.lineno) for fn, _ in _functions(ast.parse(source))
    ]


def _source_files(root: Path) -> list[Path]:
    tracked = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", "*.py"], capture_output=True, check=False
    ).stdout
    paths = (Path(os.fsdecode(raw_path)) for raw_path in tracked.split(b"\0") if raw_path)
    return [root / path for path in paths if not (set(path.parts[:-1]) & EXCLUDED_SEGMENTS)]


def _cs_version() -> str:
    out = subprocess.run(["cs", "version"], capture_output=True, text=True, check=False)
    return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else ""


NULL_SCORE = "null_score"  # `cs review` returned no score: no scorable code
SYNTAX_ERROR = "syntax_error"  # archy could not parse the file
DECODE_ERROR = "decode_error"  # the bytes are not UTF-8
UNREADABLE = "unreadable"  # the file could not be opened
DROP_REASONS = (NULL_SCORE, SYNTAX_ERROR, DECODE_ERROR, UNREADABLE)


def _measure_file(path: str) -> tuple[Flags, list[tuple[str, int, int]]] | str:
    """archy's flags and function table for one file, or the reason it cannot be measured.

    The reason is one of :data:`DROP_REASONS`. A file that returns a reason is dropped
    from the comparison and never counted as clean (#888).
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return DECODE_ERROR
    except OSError:
        return UNREADABLE
    try:
        return smells_in_source(text), _function_table(text)
    except SyntaxError:
        return SYNTAX_ERROR


def _cs_counts(path: str) -> dict[str, int]:
    """`name:line` -> the CodeScene-style count, for each function at or above the threshold."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    counted = ((fn, cs_cyclomatic(fn)) for fn, _ in _functions(tree))
    return {f"{fn.name}:{fn.lineno}": n for fn, n in counted if n >= CC_AT_LEAST}


def _serializable(flags: dict[str, Flags]) -> dict[str, dict[str, list[tuple[str, int]]]]:
    """Sets become sorted lists so the ledger row is JSON and diffs cleanly."""
    return {p: {s: sorted(v) for s, v in f.items()} for p, f in flags.items()}


def _measure_reviewed(
    review: list[dict],
) -> tuple[
    dict[str, float],
    dict[str, Flags],
    dict[str, list[tuple[str, int, int]]],
    dict[str, str],
]:
    """(cs scores, archy flags, function tables, dropped files) over `cs`'s entries."""
    scores: dict[str, float] = {}
    mine: dict[str, Flags] = {}
    tables: dict[str, list[tuple[str, int, int]]] = {}
    dropped_files: dict[str, str] = {}  # path -> reason, never counted as clean
    for entry in review:
        path = entry["path"]
        if entry.get("score") is None:
            dropped_files[path] = NULL_SCORE if Path(path).is_file() else UNREADABLE
            continue
        measured = _measure_file(path)
        if isinstance(measured, str):
            dropped_files[path] = measured
            continue
        mine[path], tables[path] = measured
        scores[path] = entry["score"]
    return scores, mine, tables, dropped_files


def run_project(name: str, root: Path) -> dict:
    """One unit: archy and `cs` flags for every source file of one project."""
    started = time.time()
    files = _source_files(root)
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
    except subprocess.TimeoutExpired:
        return {"project": name, "status": "stalled", "reason": "cs review timed out"}
    finally:
        listing.unlink(missing_ok=True)
    try:
        review = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"project": name, "status": "error", "reason": proc.stderr[-300:]}
    scores, mine, tables, dropped_files = _measure_reviewed(review)
    theirs = cs_flags([e for e in review if e["path"] in scores], tables)
    return {
        "project": name,
        "status": "ok",
        "cs_version": _cs_version(),
        # Which files parse, and so which are measured, depends on it (#1299).
        "python": platform.python_version(),
        "seconds": round(time.time() - started, 1),
        "files": len(scores),
        "dropped": len(dropped_files),
        "dropped_files": dropped_files,
        "scores": scores,
        "archy": _serializable(mine),
        "cs": _serializable(theirs["flags"]),
        "cs_cc": theirs["values"],
        "archy_cc": {p: _cs_counts(p) for p in mine},
        "unresolved": theirs["unresolved"],
    }


def _append(ledger: Path, row: dict) -> None:
    # One write per row, newline included, so a crash cannot merge two rows.
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _rows(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    return [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]


def _done(ledger: Path) -> set[str]:
    return {r["project"] for r in _rows(ledger) if r.get("status") == "ok"}


def _pool(rows: list[dict]) -> tuple[dict[str, tuple[set, set]], list[float], list[float]]:
    """Per-smell (archy, cs) flag sets, and the per-file smell count with its cs score."""
    pooled: dict[str, tuple[set, set]] = {s: (set(), set()) for s in COUNTS}
    xs: list[float] = []
    ys: list[float] = []
    for r in rows:
        for path in r["archy"]:
            for s in COUNTS:
                # A row written before the CodeScene count existed has no such list.
                pooled[s][0].update((r["project"], path, *fn) for fn in r["archy"][path].get(s, ()))
                pooled[s][1].update((r["project"], path, *fn) for fn in r["cs"][path].get(s, ()))
            # The file-level measure is over the five original detectors, as pre-registered.
            xs.append(float(sum(len(r["archy"][path][s]) for s in SMELLS)))
            ys.append(r["scores"][path])
    return pooled, xs, ys


def _agreement_line(smell: str, archy: set, cs: set) -> str:
    j = jaccard(archy, cs)
    return (
        f"{smell:38} archy {len(archy):5}  cs {len(cs):5}  both {len(archy & cs):5}  "
        f"jaccard {'n/a' if j is None else f'{j:.3f}'}"
    )


UNRECORDED = "unrecorded"  # in rows older than the field: drop reason (#888), Python (#1299)


def _dropped_split(rows: list[dict]) -> dict[str, int]:
    """How many dropped files each reason accounts for, across the rows.

    A row from before reasons were recorded has a `dropped` count and no file
    list, so its drops are reported as `unrecorded` rather than guessed.
    """
    split = dict.fromkeys(DROP_REASONS, 0)
    for r in rows:
        files = r.get("dropped_files")
        if files is None:
            split[UNRECORDED] = split.get(UNRECORDED, 0) + r.get("dropped", 0)
            continue
        for reason in files.values():
            split[reason] = split.get(reason, 0) + 1
    return split


def _shared_values(rows: list[dict]) -> Iterator[tuple[int, int]]:
    """(archy value, `cs` value) for each function both sides flag and `cs` printed a value for."""
    for r in rows:
        for path, theirs in r.get("cs_cc", {}).items():
            mine = r.get("archy_cc", {}).get(path, {})
            yield from ((mine[key], value) for key, value in theirs.items() if key in mine)


def _value_agreement(rows: list[dict]) -> tuple[int, int, dict[int, int]]:
    """(shared flags with a `cs` value, those whose value is equal, archy minus cs counts).

    `cs` prints the value for a Complex Method and not for a Brain Method, so a Brain
    Method is not measured here.
    """
    pairs = list(_shared_values(rows))
    spread: dict[int, int] = {}
    for ours, theirs in pairs:
        spread[ours - theirs] = spread.get(ours - theirs, 0) + 1
    return len(pairs), sum(o == t for o, t in pairs), dict(sorted(spread.items()))


def _per_project_line(r: dict) -> str:
    mine = {(p, *fn) for p, f in r["archy"].items() for fn in f.get(SMELL_CS_COUNT, ())}
    theirs = {(p, *fn) for p, f in r["cs"].items() for fn in f.get(SMELL_CS_COUNT, ())}
    j = jaccard(mine, theirs)
    shown = "n/a" if j is None else f"{j:.3f}"
    return f"  {r['project']:24} archy {len(mine):5}  cs {len(theirs):5}  jaccard {shown}"


def _minor(version: str) -> str:
    return version.rsplit(".", 1)[0]


def _interpreters(rows: Iterable[dict]) -> list[str]:
    """The Python minor versions behind the ``ok`` rows, ``unrecorded`` for old ones.

    The minor version is what decides which syntax `ast` accepts.
    """
    found = {
        _minor(r["python"]) if "python" in r else UNRECORDED
        for r in rows
        if r.get("status") == "ok"
    }
    return sorted(found)


class MixedInterpreters(ValueError):
    """Rows measured on different Pythons cover different files (#1299)."""


def _refuse_mixed(versions: Iterable[str]) -> None:
    found = sorted(set(versions))
    if len(found) > 1:
        raise MixedInterpreters(
            f"rows come from different Python versions ({', '.join(found)}), which parse "
            "different files, so they are not pooled; use one ledger per version"
        )


def report(rows: Iterable[dict], exclude: Iterable[str] = ()) -> str:
    """The pooled result. `exclude` drops the pilot projects, which the
    pre-registration keeps out of the result."""
    skip = set(exclude)
    kept = [r for r in rows if r.get("status") == "ok" and r["project"] not in skip]
    _refuse_mixed(_interpreters(kept))
    pooled, xs, ys = _pool(kept)
    lines = [f"projects: {len(kept)}   files: {sum(r['files'] for r in kept)}"]
    lines.append(f"python: {', '.join(_interpreters(kept)) or 'none'}")
    lines.append(_dropped_line(kept))
    lines += [_agreement_line(s, *pooled[s]) for s in COUNTS]
    lines.append(f"file-level spearman (archy smell count vs cs score): {spearman(xs, ys)}")
    lines += _value_lines(kept)
    return "\n".join(lines)


def _dropped_line(kept: list[dict]) -> str:
    split = _dropped_split(kept)
    dropped = ", ".join(f"{reason} {n}" for reason, n in split.items() if n or reason != UNRECORDED)
    return f"dropped: {sum(split.values())} ({dropped})"


def _value_lines(kept: list[dict]) -> list[str]:
    shared, equal, spread = _value_agreement(kept)
    if not shared:
        return []
    return [
        f"{SMELL_CS_COUNT}: value equal on {equal} of {shared} shared flags "
        f"({equal / shared:.3f}); archy minus cs: {spread}",
        f"{SMELL_CS_COUNT}, per project:",
        *(_per_project_line(r) for r in kept),
    ]


def _should_run(name: str, args: argparse.Namespace, done: set[str]) -> bool:
    if name in done or name in args.exclude:
        return False
    return not args.only or name in args.only


def _run_all(args: argparse.Namespace) -> None:
    # `bench/` is not a package, so `_common` imports only once this directory is on
    # `sys.path`; and the `--report` path must work without the clone machinery.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _common import CloneFailure, checkout_pin, load_manifest

    done = _done(args.ledger)
    # Before any paid work: a row from a second interpreter would spoil the ledger.
    current = _minor(platform.python_version())
    _refuse_mixed([current, *_interpreters(_rows(args.ledger))])
    for proj in load_manifest():
        name = proj["name"]
        if not _should_run(name, args, done):
            continue
        root = checkout_pin(proj)
        if isinstance(root, CloneFailure):
            _append(args.ledger, {"project": name, "status": "error", "reason": root.reason})
            continue
        try:
            _append(args.ledger, run_project(name, root))
        except Exception as exc:
            _append(args.ledger, {"project": name, "status": "error", "reason": repr(exc)})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--only", nargs="*", default=None, help="project names to run")
    ap.add_argument("--exclude", nargs="*", default=[], help="pilot projects: skip and unreport")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.report:
            if not args.ledger.exists():
                ap.error(f"no ledger at {args.ledger}")
            print(report(_rows(args.ledger), args.exclude))
            return 0
        _run_all(args)
    except MixedInterpreters as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(f"interrupted; re-run with --ledger {args.ledger} to resume", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
