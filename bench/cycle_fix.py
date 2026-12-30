#!/usr/bin/env python
"""Does `archy cycles` report a circular import before its fix, and stop after (#1262)?

The pre-registration is `docs/research/CYCLE_FIX_PREREG.md`; nothing here decides
what a number means. The sample is every commit of a bench repository whose
message names a circular import and whose diff deletes an import line, fixed in
`bench/cycle_fix_sample.json` before any scan. For each one `archy cycles` is run
on the parent and on the commit, and the row says whether a deleted import line
was an edge of a reported cycle, and what became of that edge's two modules.

Usage:
    uv run python bench/cycle_fix.py sample     # rewrite the sample file from the clones
    uv run python bench/cycle_fix.py run        # resumes; one ledger row per commit
    uv run python bench/cycle_fix.py report

No agent time is spent. `run` exits 1 when a commit is left with an error and 130
when interrupted; run it again for both.

archy:owns        deleted_imports, focused, in_a_cycle, key, main, matching_commits,
                  measure, outcome, projects, report, run, sample, scan, units
archy:gates       exit 1 (hardcoded), exit 130 (hardcoded),
                  non-zero exit (param:identity)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path

from _common import REPO_ROOT, git, load_manifest, worktree_at
from _supervise import Ledger
from affected_recall import _archy, _measurable, archy_identity

STATE = REPO_ROOT / "bench" / "cache" / "cycle_fix"
CLONES = REPO_ROOT / "bench" / "repo_cache"
SAMPLE = REPO_ROOT / "bench" / "cycle_fix_sample.json"

# What a commit message must say, and what its diff must delete, to be sampled.
MESSAGE = "circular import|import cycle|cyclic import|circular dependenc"
IMPORT_LINE = re.compile(r"^\s*(from\s+\S+\s+import\b|import\s+\S)")
HUNK = re.compile(r"^@@ -(\d+)")
PER_PROJECT = 20
# A commit deleting more import lines than this is reported apart and carries no
# claim: it would touch an edge of some cycle by chance.
FOCUSED_AT_MOST = 5

# The bars of the pre-registration.
MIN_SAMPLE = 20
MIN_DETECTED = 20
MISSES_AT_MOST = 0.05
STILL_AT_MOST = 0.20
LABEL_AT_LEAST = 0.10

REFUSAL_EXIT = 2
UNDETECTED_CAUSES = ("not_a_cycle_fix", "outside_scan", "not_static", "archy_miss")


def _must(done) -> str:
    if done.returncode != 0:
        raise ValueError(f"{done.args} exited {done.returncode}: {done.stderr.strip()}")
    return done.stdout


# --- the sample ----------------------------------------------------------------------


def projects() -> list[dict]:
    """The bench repositories, without archy itself."""
    return [project for project in load_manifest() if project["name"] != "archy"]


def matching_commits(clone: Path, tip: str, src_dir: str, *, matching: bool = True) -> list[str]:
    """First-parent commits with exactly one parent, up to `tip`, that change a file under
    `src_dir` and whose message matches `MESSAGE` (or, with `matching` off, does
    not); newest first."""
    invert = [] if matching else ["--invert-grep"]
    out = _must(
        git(
            *("-C", str(clone), "log", "--first-parent", "--min-parents=1", "--max-parents=1"),
            *("-i", "-E", f"--grep={MESSAGE}", *invert, "--format=%H", tip, "--", src_dir),
        )
    )
    return out.split()


def deleted_imports(clone: Path, commit: str, src_dir: str) -> dict[str, list[int]]:
    """The import lines the commit deletes from `.py` files under `src_dir`: the
    file's path relative to `src_dir`, and the lines' numbers in the parent."""
    diff = _must(git("-C", str(clone), "diff", "-U0", f"{commit}^", commit, "--", src_dir))
    prefix = "" if src_dir == "." else src_dir.rstrip("/") + "/"
    found: dict[str, list[int]] = {}
    path, line = None, 0
    for text in diff.splitlines():
        if text.startswith("--- "):
            old = text[6:] if text.startswith("--- a/") else ""
            path = old.removeprefix(prefix) if old.endswith(".py") else None
        elif hunk := HUNK.match(text):
            line = int(hunk[1])
        elif text.startswith("-") and not text.startswith("---"):
            if path is not None and IMPORT_LINE.match(text[1:]):
                found.setdefault(path, []).append(line)
            line += 1
    return found


def _deleting(project: dict, *, matching: bool) -> Iterator[dict]:
    """The project's commits that delete an import line, newest first."""
    clone = CLONES / project["name"]
    for commit in matching_commits(clone, project["sha"], project["src_dir"], matching=matching):
        deleted = deleted_imports(clone, commit, project["src_dir"])
        if deleted:
            yield {"project": project["name"], "commit": commit, "deleted": deleted}


def sample() -> list[dict]:
    """Up to `PER_PROJECT` fix commits a project, newest first, each with the import
    lines it deletes; a commit that deletes none is not sampled. Then, for each
    focused fix commit, one focused commit of the same project whose message does
    not name a cycle: the controls."""
    chosen = []
    for project in projects():
        fixes = list(islice(_deleting(project, matching=True), PER_PROJECT))
        others = (unit for unit in _deleting(project, matching=False) if focused(unit))
        controls = islice(others, sum(focused(unit) for unit in fixes))
        chosen += fixes + [{**unit, "control": True} for unit in controls]
    return chosen


def units() -> list[dict]:
    return json.loads(SAMPLE.read_text())["units"]


def key(unit: dict) -> str:
    return f"{unit['project']}@{unit['commit']}"


# --- one commit --------------------------------------------------------------------


def _kept_cycle(cycle: dict, files: set[str]) -> dict:
    """A reported cycle, with only the edges that start in one of `files`."""
    edges = [
        {name: edge[name] for name in ("source", "target", "path", "lines", "deferred")}
        for edge in cycle["edges"]
        if edge["path"] in files
    ]
    return {"modules": cycle["modules"], "import_time": cycle["import_time"], "edges": edges}


def scan(root: Path, files: set[str], *, type_checking: bool = True) -> dict:
    """`archy cycles` on `root`: its cycles, or that it refused or crashed."""
    flags = [] if type_checking else ["--exclude-type-checking"]
    done = _archy("cycles", str(root), "--format", "json", *flags)
    if done.returncode == REFUSAL_EXIT:
        return {"status": "refused", "reason": done.stderr.strip()[:300]}
    if done.returncode != 0:
        return {"status": "crashed", "reason": done.stderr.strip()[-300:]}
    printed = json.loads(done.stdout)
    cycles = printed["cycles"] if isinstance(printed, dict) else printed
    return {"status": "ok", "cycles": [_kept_cycle(cycle, files) for cycle in cycles]}


def _scans(clone: Path, ref: str, src_dir: str, files: set[str]) -> dict:
    """Both scans of `src_dir` at `ref`: every import, and without the ones under
    `if TYPE_CHECKING:`."""
    with worktree_at(clone, ref) as tree:
        root = tree / src_dir
        if not root.is_dir():
            missing = {"status": "refused", "reason": f"{src_dir} is not in this commit"}
            return {"all": missing, "no_type_checking": missing}
        return {
            "all": scan(root, files),
            "no_type_checking": scan(root, files, type_checking=False),
        }


def measure(unit: dict, identity: dict) -> dict:
    """The cycles archy reports on the parent and on the commit, each with and
    without the imports under `if TYPE_CHECKING:`."""
    project = next(p for p in projects() if p["name"] == unit["project"])
    clone = CLONES / unit["project"]
    files = set(unit["deleted"])
    parent = _scans(clone, f"{unit['commit']}^", project["src_dir"], files)
    child = _scans(clone, unit["commit"], project["src_dir"], files)
    return {
        "archy": identity,
        "control": unit.get("control", False),
        "deleted": unit["deleted"],
        "parent": parent["all"],
        "parent_no_type_checking": parent["no_type_checking"],
        "child": child["all"],
        "child_no_type_checking": child["no_type_checking"],
    }


def _hits(row: dict) -> list[tuple[str, str]]:
    """The deleted import lines that were edges of a cycle reported on the parent,
    as (importing module, imported module)."""
    pairs = []
    for cycle in row["parent"]["cycles"]:
        for edge in cycle["edges"]:
            if set(edge["lines"]) & set(row["deleted"].get(edge["path"], ())):
                pairs.append((edge["source"], edge["target"]))
    return sorted(set(pairs))


def _shared(cycles: list[dict], pair: tuple[str, str]) -> dict | None:
    """The cycle both modules of `pair` are in, if any."""
    return next((cycle for cycle in cycles if set(pair) <= set(cycle["modules"])), None)


def _explained(cycles: list[dict], pair: tuple[str, str]) -> bool:
    """Whether the cycle still holding `pair` is marked as unable to fail at import
    time, or the edge itself is marked deferred."""
    cycle = _shared(cycles, pair)
    if cycle is None or not cycle["import_time"]:
        return True
    edges = [edge for edge in cycle["edges"] if (edge["source"], edge["target"]) == pair]
    return bool(edges) and all(edge["deferred"] for edge in edges)


def outcome(row: dict) -> str:
    """One of: "unmeasured" (a scan refused or crashed), "undetected" (no deleted
    import line was an edge of a reported cycle), or what became of the edges that
    were: "gone", "gone_without_type_checking", "labelled" or "still"."""
    scans = (row["parent"], row["child"], row["child_no_type_checking"])
    if any(scan["status"] != "ok" for scan in scans):
        return "unmeasured"
    hits = _hits(row)
    return _fate(row, hits) if hits else "undetected"


def _fate(row: dict, hits: list[tuple[str, str]]) -> str:
    """What the commit did to the reported edges, by the first that applies."""
    if not any(_shared(row["child"]["cycles"], pair) for pair in hits):
        return "gone"
    if not any(_shared(row["child_no_type_checking"]["cycles"], pair) for pair in hits):
        return "gone_without_type_checking"
    if all(_explained(row["child"]["cycles"], pair) for pair in hits):
        return "labelled"
    return "still"


def focused(row: dict) -> bool:
    """Whether a commit (a sampled unit or its row) deletes few enough import lines."""
    return sum(len(lines) for lines in row["deleted"].values()) <= FOCUSED_AT_MOST


def in_a_cycle(row: dict) -> bool:
    """The looser reading, for comparison with the paper's Pylint figure: a file
    the commit deletes an import from starts some edge of a reported cycle."""
    return any(cycle["edges"] for cycle in row["parent"]["cycles"])


# --- the report ----------------------------------------------------------------------


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _detection(detected: int, causes: Counter) -> dict:
    """The detection reading, once every undetected commit has a cause."""
    misses = causes["archy_miss"]
    share = _share(misses, detected + misses)
    return {
        "archy_misses": misses,
        "miss_share": share,
        "reading": "reports" if share is not None and share <= MISSES_AT_MOST else "misses",
    }


def _credit(counts: Counter, detected: int) -> dict:
    """The credit reading: of the fixes whose cycle was reported, how many are
    still reported as an import-time cycle afterwards, and how many carry a label."""
    if detected < MIN_DETECTED:
        return {"reading": "inconclusive"}
    still = _share(counts["still"], detected)
    labelled = _share(counts["labelled"], detected)
    return {
        "still_share": still,
        "labelled_share": labelled,
        "reading": "credited" if still <= STILL_AT_MOST else "not_credited",
        "label": "in_use" if labelled >= LABEL_AT_LEAST else "rare",
    }


def _causes(outcomes: dict[str, str], classified: dict[str, str]) -> dict:
    """The undetected commits, the ones still without a cause, and the causes given."""
    undetected = sorted(name for name, result in outcomes.items() if result == "undetected")
    unclassified = [name for name in undetected if classified.get(name) not in UNDETECTED_CAUSES]
    causes = Counter(classified[name] for name in undetected if name not in unclassified)
    return {
        "undetected": undetected,
        "unclassified": unclassified,
        "causes": dict(sorted(causes.items())),
    }


def report(rows: dict[str, dict], classified: dict[str, str]) -> dict:
    """The numbers the pre-registration names, on the focused commits. `classified`
    gives each undetected commit its cause, by hand; the detection reading is
    withheld until all have one. The wide commits get their outcome counts only."""
    controls = [outcome(row) for row in rows.values() if row.get("control")]
    rows = {name: row for name, row in rows.items() if not row.get("control")}
    wide = Counter(outcome(row) for row in rows.values() if not focused(row))
    rows = {name: row for name, row in rows.items() if focused(row)}
    outcomes = {name: outcome(row) for name, row in rows.items()}
    counts = Counter(outcomes.values())
    measured = len(rows) - counts["unmeasured"]
    detected = measured - counts["undetected"]
    given = _causes(outcomes, classified)
    enough = measured >= MIN_SAMPLE
    readable = enough and not given["unclassified"]
    withheld = {"reading": "withheld"}
    return {
        "sampled": len(units()),
        "rows": len(rows),
        "wide": dict(sorted(wide.items())),
        "measured": measured,
        "outcomes": dict(sorted(counts.items())),
        "detected": detected,
        "detected_share": _share(detected, measured),
        "in_a_cycle": sum(in_a_cycle(rows[n]) for n, o in outcomes.items() if o != "unmeasured"),
        "by_project": _by_project(outcomes),
        "control": _control(controls),
        **given,
        "enough": enough,
        "detection": _detection(detected, Counter(given["causes"])) if readable else withheld,
        "credit": _credit(counts, detected),
    }


def _control(outcomes: list[str]) -> dict:
    """The same reading on commits whose message names no cycle: how often an
    ordinary deleted import was an edge of a reported cycle."""
    counts = Counter(outcomes)
    measured = len(outcomes) - counts["unmeasured"]
    detected = measured - counts["undetected"]
    return {
        "measured": measured,
        "detected": detected,
        "detected_share": _share(detected, measured),
        "outcomes": dict(sorted(counts.items())),
    }


def _by_project(outcomes: dict[str, str]) -> dict[str, dict[str, int]]:
    table: dict[str, Counter] = {}
    for name, result in outcomes.items():
        table.setdefault(name.split("@")[0], Counter())[result] += 1
    return {project: dict(sorted(counts.items())) for project, counts in sorted(table.items())}


# --- stages --------------------------------------------------------------------------


def _ledger() -> Ledger:
    return Ledger(STATE / "ledger.jsonl")


def _record(ledger: Ledger, unit: dict, identity: dict) -> str:
    """One ledger row for the commit. A refusal or crash of archy is a result and is
    "ok"; an exception here is an "error" row and is tried again."""
    try:
        row, status = measure(unit, identity), "ok"
    except Exception as crash:  # one bad commit must not end the batch
        row, status = {"error": repr(crash)}, "error"
    if archy_identity() != identity:
        raise SystemExit(f"archy changed under the run at {key(unit)}; it is not recorded")
    ledger.record(key(unit), row, status=status)
    print(f"{status} {key(unit)} {row.get('error', '')}".rstrip(), flush=True)
    return status


def _done(ledger: Ledger, unit: dict, identity: dict) -> bool:
    """Whether the commit has an "ok" row. Stops the run if another archy wrote it."""
    row = ledger.get(key(unit))
    if row is not None and row["archy"] != identity:
        raise SystemExit(f"{key(unit)} was measured with another archy ({row['archy']})")
    return row is not None


def run() -> None:
    """Measure every sampled commit without an "ok" row."""
    identity = _measurable(archy_identity())
    ledger = _ledger()
    errors = 0
    try:
        for unit in units():
            if not _done(ledger, unit, identity):
                errors += _record(ledger, unit, identity) == "error"
    except KeyboardInterrupt:
        print("interrupted; run the same command again to resume", file=sys.stderr)
        raise SystemExit(130) from None
    if errors:
        print(f"{errors} commits left with an error; run again to retry them", file=sys.stderr)
        raise SystemExit(1)


def _sample_stage() -> None:
    pins = {project["name"]: project["sha"] for project in projects()}
    body = {"message": MESSAGE, "per_project": PER_PROJECT, "pins": pins, "units": sample()}
    SAMPLE.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")
    print(f"{len(body['units'])} commits written to {SAMPLE}")


def _report_stage(classified: Path | None) -> None:
    ledger = _ledger()
    rows = {key(unit): row for unit in units() if (row := ledger.get(key(unit)))}
    causes = json.loads(classified.read_text()) if classified else {}
    print(json.dumps(report(rows, causes), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["sample", "run", "report"])
    parser.add_argument("--classified", type=Path, help="JSON of commit key to undetected cause")
    given = parser.parse_args()
    if given.stage == "sample":
        _sample_stage()
    elif given.stage == "run":
        run()
    else:
        _report_stage(given.classified)


if __name__ == "__main__":
    main()
