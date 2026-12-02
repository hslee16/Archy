#!/usr/bin/env python
"""archy's own CodeScene score, weighted by code lines (the epic's metric, #896).

CodeScene's project figure is a LoC-weighted average of per-file scores, because a
5,000-line file at 2.0 outweighs two tiny perfect ones (their docs: 2.0 at 5,000 lines
plus 10.0 at 100 and 10.0 at 10 is 7.33 unweighted and far lower weighted). The
unweighted mean of file scores flatters a codebase whose small files are all 10, so
this reports both and says which one counts.

Files `cs review` returns no score for (no scorable code) are dropped, never counted
as 10. "Code lines" here are non-blank, non-comment lines, a close stand-in for
CodeScene's own "comments stripped away" figure, not identical to it.

Needs the CodeScene CLI (`cs`) and `cs auth`; it is a dev tool, not run in CI.

`--since REF` measures REF in a throwaway `git worktree` and the working tree, and
prints both weighted scores, the delta and the files that moved the most (#911). A
file on one side only is listed as added or removed, so a module split shows the old
file leaving and the new ones arriving. It reports a vendor score and a line count:
it does not claim the code improved, and a PR that raises the number by making a file
longer shows that in the per-file table.

Usage:
    uv run python bench/code_health.py
    uv run python bench/code_health.py --top 15
    uv run python bench/code_health.py --json
    uv run python bench/code_health.py --since origin/main

archy:owns        changed_files, code_lines, gap_table, main, measure, measure_at,
                  unweighted_mean, weighted_mean
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

Row = tuple[str, float, int]  # path, score, code lines


def code_lines(text: str) -> int:
    """Lines that hold code: not blank, not comment-only. Docstring lines count."""
    return sum(1 for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#"))


def weighted_mean(rows: list[Row]) -> float | None:
    """Mean of scores weighted by code lines; None when there is nothing to weigh."""
    total = sum(loc for _, _, loc in rows)
    return sum(score * loc for _, score, loc in rows) / total if total else None


def unweighted_mean(rows: list[Row]) -> float | None:
    return sum(score for _, score, _ in rows) / len(rows) if rows else None


def gap_table(rows: list[Row], top: int) -> list[tuple[str, float, int, float, float]]:
    """The files that cost the most: (path, score, lines, share of gap, cumulative share).

    A file's cost is its lines times its distance from 10, so a big mediocre file
    outranks a small bad one, which is the order the weighted average rewards.
    """
    ranked = sorted(rows, key=lambda r: (10 - r[1]) * r[2], reverse=True)
    gap = sum((10 - score) * loc for _, score, loc in rows)
    out, running = [], 0.0
    for path, score, loc in ranked[:top]:
        share = (10 - score) * loc / gap if gap else 0.0
        running += share
        out.append((path, score, loc, share, running))
    return out


def _tracked_sources(root: Path) -> list[Path]:
    listing = subprocess.run(
        ["git", "-C", str(root), "ls-files", "src/archy/*.py", "src/archy/**/*.py"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [root / p for p in listing]


def measure(root: Path) -> list[Row]:
    """Score every tracked source file with `cs review`; unscored files are dropped."""
    if shutil.which("cs") is None:
        raise ValueError("the CodeScene CLI (`cs`) is not on PATH")
    files = _tracked_sources(root)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write("\n".join(str(f) for f in files))
        listing = Path(fh.name)
    try:
        proc = subprocess.run(
            ["cs", "review", "--file-list", str(listing), "--output-format", "json"],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        listing.unlink(missing_ok=True)
    try:
        reviewed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"`cs review` gave no result (is `cs auth` done?): {proc.stderr.strip()}"
        ) from exc
    return [
        (Path(entry["path"]).relative_to(root).as_posix(), entry["score"], code_lines(_read(entry)))
        for entry in reviewed
        if entry.get("score") is not None
    ]


def _read(entry: dict) -> str:
    return Path(entry["path"]).read_text(encoding="utf-8")


@contextmanager
def _worktree_at(root: Path, ref: str) -> Iterator[Path]:
    """A detached checkout of `ref`, removed on every exit path, `.archy/` untouched.

    Raises ValueError naming the cause when `root` is not a git repository or `ref`
    is not a commit, rather than measuring something else.
    """
    git = ["git", "-C", str(root)]
    probe = subprocess.run(
        [*git, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        raise ValueError(f"{ref!r} is not a commit in {root} (or {root} is not a git repository)")
    parent = Path(tempfile.mkdtemp(prefix="archy-health-at-ref-"))
    tree = parent / "tree"
    try:
        subprocess.run(
            [*git, "worktree", "add", "--detach", str(tree), ref],
            capture_output=True,
            text=True,
            check=True,
        )
        yield tree
    finally:
        shutil.rmtree(parent, ignore_errors=True)
        subprocess.run([*git, "worktree", "prune"], capture_output=True, check=False)


def measure_at(root: Path, ref: str) -> list[Row]:
    """`measure` for the tracked sources as they were at `ref`."""
    with _worktree_at(root, ref) as tree:
        return measure(tree)


def changed_files(before: list[Row], after: list[Row]) -> list[dict]:
    """Per-file movement between two measurements, largest first.

    A file on one side only is `added` or `removed`. Movement is the change in the
    file's gap (lines times distance from 10), so a split reads as the old file's gap
    leaving and the new files' gaps arriving; ties go to the path.
    """
    old = {path: (score, loc) for path, score, loc in before}
    new = {path: (score, loc) for path, score, loc in after}
    out = []
    for path in sorted(old.keys() | new.keys()):
        score_a, loc_a = old.get(path, (None, 0))
        score_b, loc_b = new.get(path, (None, 0))
        gap_a = 0.0 if score_a is None else (10 - score_a) * loc_a
        gap_b = 0.0 if score_b is None else (10 - score_b) * loc_b
        if (score_a, loc_a) == (score_b, loc_b):
            continue
        status = "added" if score_a is None else "removed" if score_b is None else "changed"
        out.append(
            {
                "path": path,
                "status": status,
                "before": score_a,
                "after": score_b,
                "lines_before": loc_a,
                "lines_after": loc_b,
                "gap_change": gap_b - gap_a,
            }
        )
    return sorted(out, key=lambda r: (-abs(r["gap_change"]), r["path"]))


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--top", type=int, default=10, help="files to list in the table")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--since", metavar="REF", help="compare the working tree with this git ref")
    return ap


def _report(rows: list[Row], args: argparse.Namespace) -> int:
    weighted, plain = weighted_mean(rows), unweighted_mean(rows)
    table = gap_table(rows, args.top)
    if args.json:
        keys = ("path", "score", "lines", "share", "cumulative")
        gap = [dict(zip(keys, t, strict=True)) for t in table]
        summary = {"files": len(rows), "code_lines": sum(r[2] for r in rows)}
        summary.update({"weighted": weighted, "unweighted": plain, "gap": gap})
        print(json.dumps(summary, indent=2))
        return 0
    if weighted is None or plain is None:
        print("no scorable files", file=sys.stderr)
        return 1
    print(f"files {len(rows)}   code lines {sum(r[2] for r in rows)}")
    print(f"LoC-weighted {weighted:.2f}   (this is the number that counts)")
    print(f"unweighted   {plain:.2f}   (flatters: small perfect files offset big bad ones)")
    print("\nlargest contributors to the gap (lines x distance from 10):")
    for path, score, loc, share, running in table:
        print(f"  {path:34} score {score:5.2f}  lines {loc:5}  ", end="")
        print(f"share {share:6.1%}  cumulative {running:6.1%}")
    return 0


def _delta(before: list[Row], after: list[Row]) -> dict:
    """Both measurements side by side. A mean over nothing is None, never 0 or 10."""
    w_before, w_after = weighted_mean(before), weighted_mean(after)
    moved = None if w_before is None or w_after is None else w_after - w_before
    return {
        "weighted_before": w_before,
        "weighted_after": w_after,
        "weighted_delta": moved,
        "unweighted_before": unweighted_mean(before),
        "unweighted_after": unweighted_mean(after),
        "files": changed_files(before, after),
    }


def _score(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _report_since(before: list[Row], after: list[Row], args: argparse.Namespace) -> int:
    delta = _delta(before, after)
    if args.json:
        print(json.dumps({**delta, "ref": args.since}, indent=2))
        return 0
    moved = delta["weighted_delta"]
    sign = "n/a" if moved is None else f"{moved:+.2f}"
    print(
        f"LoC-weighted {_score(delta['weighted_before'])} -> {_score(delta['weighted_after'])}"
        f"   delta {sign}   (this is the number that counts)"
    )
    print(
        f"unweighted   {_score(delta['unweighted_before'])} -> {_score(delta['unweighted_after'])}"
        "   (flatters: small perfect files offset big bad ones)"
    )
    print(f"\nfiles that moved the most against {args.since} (change in lines x distance from 10):")
    for row in delta["files"][: args.top]:
        print(
            f"  {row['path']:34} {row['status']:8} score {_score(row['before'])} -> "
            f"{_score(row['after'])}  lines {row['lines_before']} -> {row['lines_after']}"
        )
    return 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    args = _parser().parse_args(argv)
    root = root or Path(__file__).resolve().parent.parent
    try:
        if args.since is None:
            return _report(measure(root), args)
        return _report_since(measure_at(root, args.since), measure(root), args)
    except ValueError as exc:
        print(f"# refusing to run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
