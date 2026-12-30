#!/usr/bin/env python
"""Does `archy cycles` report a circular import before its fix, and stop after (#1262)?

The pre-registration is `docs/research/CYCLE_FIX_PREREG.md`; nothing here decides
what a number means. The sample is, for each bench repository other than archy, the
newest 20 first-parent commits whose message names a circular import and whose
diff deletes an import line under the source directory, plus one control commit
for each of those that deletes few import lines. It is fixed in
`bench/cycle_fix_sample.json`, and each of the fix commits that carry a claim has
a label in `bench/cycle_fix_labels.json`, both written before any scan.

For each commit `archy cycles` is run on the parent and on the commit, with and
without the imports under `if TYPE_CHECKING:`, and the row keeps the four scans.
`report` reads from them whether a deleted import line was an edge of a reported
cycle, and what became of that edge's two modules.

Usage:
    uv run python bench/cycle_fix.py sample     # rewrite the sample file from the clones
    uv run python bench/cycle_fix.py run        # resumes; one ledger row per commit
    uv run python bench/cycle_fix.py report

No agent time is spent. `run` exits 1 when a commit is left with an error and 130
when interrupted; run it again for both.

archy:owns        deleted_imports, edge_kept, focused, in_a_cycle, key, labels, main,
                  matching_commits, measure, outcome, projects, report, run, sample,
                  scan, still_size, units
archy:gates       exit 1 (hardcoded), exit 130 (hardcoded),
                  non-zero exit (param:identity)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path

from _common import REPO_ROOT, git, load_manifest, worktree_at
from _supervise import Ledger
from affected_recall import _archy, _measurable, _must, archy_identity

STATE = REPO_ROOT / "bench" / "cache" / "cycle_fix"
CLONES = REPO_ROOT / "bench" / "repo_cache"
SAMPLE = REPO_ROOT / "bench" / "cycle_fix_sample.json"
LABELS = REPO_ROOT / "bench" / "cycle_fix_labels.json"

# What a commit message must say, and what its diff must delete, to be sampled.
MESSAGE = "circular import|import cycle|cyclic import|circular dependenc"
IMPORT_LINE = re.compile(r"^\s*(from\s+\S+\s+import\b|import\s+\S)")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? ")
PER_PROJECT = 20
# A commit deleting more import lines than this is reported apart and carries no
# claim: it would touch an edge of some cycle by chance.
FOCUSED_AT_MOST = 5
# The diff is read the same way on every machine.
DIFF = ("-c", "diff.algorithm=myers", "-c", "diff.renames=true", "-c", "diff.noprefix=false")

# The label that makes a fix commit count toward the readings, and the bars.
REAL = "cycle_fix"
KINDS = (REAL, "python2_implicit", "outside_scan", "not_static", "not_a_cycle_fix")
MIN_REAL = 20
MIN_CREDITABLE = 20
MISSES_AT_MOST = 0.05
KEPT_AT_MOST = 0.20
LABEL_AT_LEAST = 0.10
SPECIFIC_AT_LEAST = 0.10

REFUSAL_EXIT = 2
NOTHING_SCANNED = "0 internal modules scanned"
PARENT_SCANS = ("parent", "parent_no_type_checking")
SCANS = (*PARENT_SCANS, "child", "child_no_type_checking")
# The outcomes of a detected commit that say archy had already set the cycle
# aside before the fix; a fix gets no credit for those.
ALREADY = ("parent_labelled", "parent_type_checking_only")


# --- the sample ----------------------------------------------------------------------


def projects() -> list[dict]:
    """The bench repositories, without archy itself."""
    return [project for project in load_manifest() if project["name"] != "archy"]


def matching_commits(clone: Path, tip: str, src_dir: str, *, matching: bool = True) -> list[str]:
    """First-parent commits with exactly one parent, up to `tip`, that change a file
    under `src_dir` and whose message matches `MESSAGE` (or, with `matching` off,
    does not); newest first."""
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
    diff = _must(git("-C", str(clone), *DIFF, "diff", "-U0", f"{commit}^", commit, "--", src_dir))
    prefix = "" if src_dir == "." else src_dir.rstrip("/") + "/"
    found: dict[str, list[int]] = {}
    path, line, left = None, 0, 0
    for text in diff.splitlines():
        if left and text.startswith("-"):
            if path is not None and IMPORT_LINE.match(text[1:]):
                found.setdefault(path, []).append(line)
            line, left = line + 1, left - 1
        elif text.startswith("--- "):
            old = text[6:] if text.startswith("--- a/") else ""
            path = old.removeprefix(prefix) if old.endswith(".py") else None
        elif hunk := HUNK.match(text):
            line, left = int(hunk[1]), int(hunk[2] or 1)
    return found


def _deleting(project: dict, tip: str, *, matching: bool) -> Iterator[dict]:
    """The project's commits up to `tip` that delete an import line, newest first."""
    clone = CLONES / project["name"]
    for commit in matching_commits(clone, tip, project["src_dir"], matching=matching):
        deleted = deleted_imports(clone, commit, project["src_dir"])
        if deleted:
            yield {"project": project["name"], "commit": commit, "deleted": deleted}


def _control_for(project: dict, fix: dict, taken: set[str]) -> dict | None:
    """The nearest commit before `fix` that names no cycle, is focused and is not
    already a control."""
    older = _deleting(project, f"{fix['commit']}^", matching=False)
    for unit in older:
        if focused(unit) and unit["commit"] not in taken:
            taken.add(unit["commit"])
            return {**unit, "control": True, "for": fix["commit"]}
    return None


def sample() -> list[dict]:
    """Up to `PER_PROJECT` fix commits a project, newest first, each with the import
    lines it deletes; a commit that deletes none is not sampled. Then one control
    for each focused fix commit, where the history before it has one."""
    chosen = []
    for project in projects():
        fixes = list(islice(_deleting(project, project["sha"], matching=True), PER_PROJECT))
        taken: set[str] = set()
        controls = [_control_for(project, fix, taken) for fix in fixes if focused(fix)]
        chosen += fixes + [control for control in controls if control is not None]
    return chosen


def units() -> list[dict]:
    return json.loads(SAMPLE.read_text())["units"]


def labels() -> dict[str, str]:
    """The kind each focused fix commit was given by hand, from its message and diff."""
    return {name: entry["label"] for name, entry in json.loads(LABELS.read_text()).items()}


def key(unit: dict) -> str:
    return f"{unit['project']}@{unit['commit']}"


def focused(row: dict) -> bool:
    """Whether a commit (a sampled unit or its row) deletes few enough import lines."""
    return sum(len(lines) for lines in row["deleted"].values()) <= FOCUSED_AT_MOST


# --- one commit --------------------------------------------------------------------


def _kept_cycle(cycle: dict, files: set[str]) -> dict:
    """A reported cycle, with only the edges that start in one of `files`."""
    edges = [
        {name: edge[name] for name in ("source", "target", "path", "lines", "deferred")}
        for edge in cycle["edges"]
        if edge["path"] in files
    ]
    return {"modules": cycle["modules"], "import_time": cycle["import_time"], "edges": edges}


def _failure(done: subprocess.CompletedProcess) -> dict | None:
    """Why a finished `archy cycles` gave nothing to read, if it did not."""
    if done.returncode == REFUSAL_EXIT:
        return {"status": "refused", "reason": done.stderr.strip()[:300]}
    if done.returncode != 0:
        return {"status": "crashed", "reason": done.stderr.strip()[-300:]}
    if NOTHING_SCANNED in done.stderr:
        return {"status": "empty", "reason": NOTHING_SCANNED}
    return None


def _printed(stdout: str) -> dict:
    """What `archy cycles` printed. It prints a bare list of cycles when it has
    nothing else to say."""
    printed = json.loads(stdout)
    return {"cycles": printed, "unparsed_files": []} if isinstance(printed, list) else printed


def scan(root: Path, files: set[str], *, type_checking: bool = True) -> dict:
    """`archy cycles` on `root`: its cycles, or that it refused, crashed, ran out of
    time, found no module to scan or could not parse one of `files`."""
    flag = "--include-type-checking" if type_checking else "--exclude-type-checking"
    try:
        done = _archy("cycles", str(root), "--format", "json", flag)
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "reason": "archy cycles passed its time limit"}
    failure = _failure(done)
    if failure is not None:
        return failure
    printed = _printed(done.stdout)
    unparsed = sorted(set(printed["unparsed_files"]) & files)
    if unparsed:
        return {"status": "unparsed", "reason": ", ".join(unparsed)}
    return {"status": "ok", "cycles": [_kept_cycle(cycle, files) for cycle in printed["cycles"]]}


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


def _edges(cycle: dict, pair: tuple[str, str]) -> list[dict]:
    return [edge for edge in cycle["edges"] if (edge["source"], edge["target"]) == pair]


def _explained(cycles: list[dict], pair: tuple[str, str]) -> bool:
    """Whether the cycle holding `pair` is marked as unable to fail at import time,
    or the edge between the two is there and marked deferred. True when no cycle
    holds the pair."""
    cycle = _shared(cycles, pair)
    if cycle is None or not cycle["import_time"]:
        return True
    edges = _edges(cycle, pair)
    return bool(edges) and all(edge["deferred"] for edge in edges)


def outcome(row: dict) -> str:
    """One of: "unmeasured" (one of the four scans is not "ok"), "undetected" (no
    deleted import line was an edge of a cycle reported on the parent), one of
    `ALREADY` (archy had set the cycle aside before the fix), or what became of the
    reported edges: "gone", "gone_without_type_checking", "labelled" or "still"."""
    if any(row[name]["status"] != "ok" for name in SCANS):
        return "unmeasured"
    hits = _hits(row)
    if not hits:
        return "undetected"
    return _before(row, hits) or _fate(row, hits)


def _before(row: dict, hits: list[tuple[str, str]]) -> str | None:
    """What archy already said of the reported edges on the parent, if it had set
    every one of them aside."""
    if all(_explained(row["parent"]["cycles"], pair) for pair in hits):
        return "parent_labelled"
    if not any(_shared(row["parent_no_type_checking"]["cycles"], pair) for pair in hits):
        return "parent_type_checking_only"
    return None


def _fate(row: dict, hits: list[tuple[str, str]]) -> str:
    """What the commit did to the reported edges, by the first that applies."""
    if not any(_shared(row["child"]["cycles"], pair) for pair in hits):
        return "gone"
    if not any(_shared(row["child_no_type_checking"]["cycles"], pair) for pair in hits):
        return "gone_without_type_checking"
    if all(_explained(row["child"]["cycles"], pair) for pair in hits):
        return "labelled"
    return "still"


def edge_kept(row: dict) -> bool:
    """For a "still" commit: whether an import between the two modules of a reported
    edge is itself still an edge of a cycle. False is a retarget or a move: the
    import is gone and other imports keep the two modules together."""
    return any(_edges(cycle, pair) for pair in _hits(row) for cycle in row["child"]["cycles"])


def still_size(row: dict) -> int:
    """For a "still" commit: the size of the largest cycle that holds the two modules
    of a reported edge after the fix."""
    held = (_shared(row["child"]["cycles"], pair) for pair in _hits(row))
    return max(len(cycle["modules"]) for cycle in held if cycle is not None)


def in_a_cycle(row: dict) -> bool:
    """The looser reading, for comparison with the paper's Pylint figure: a file
    the commit deletes an import from starts some edge of a reported cycle."""
    return any(cycle["edges"] for cycle in row["parent"]["cycles"])


# --- the report ----------------------------------------------------------------------


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _tally(rows: list[dict]) -> dict:
    """Outcome counts of some rows, and the shares read from them."""
    outcomes = [outcome(row) for row in rows]
    counts = Counter(outcomes)
    measured = len(rows) - counts["unmeasured"]
    detected = measured - counts["undetected"]
    creditable = detected - sum(counts[name] for name in ALREADY)
    stills = [row for row, result in zip(rows, outcomes, strict=True) if result == "still"]
    kept = sum(edge_kept(row) for row in stills)
    return {
        "rows": len(rows),
        "measured": measured,
        "detected": detected,
        "detected_share": _share(detected, measured),
        "in_a_cycle": sum(
            in_a_cycle(row)
            for row, result in zip(rows, outcomes, strict=True)
            if result != "unmeasured"
        ),
        "creditable": creditable,
        "still_share": _share(counts["still"], creditable),
        "gone_share": _share(counts["gone"], creditable),
        "labelled_share": _share(counts["labelled"], creditable),
        "still_edge_kept": kept,
        "kept_share": _share(kept, creditable),
        "still_cycle_sizes": sorted(still_size(row) for row in stills),
        "outcomes": dict(sorted(counts.items())),
    }


def _detection(real: dict) -> dict:
    """The detection reading, on the measured commits labelled as real cycle fixes."""
    if real["measured"] < MIN_REAL:
        return {"reading": "inconclusive"}
    misses = real["measured"] - real["detected"]
    share = _share(misses, real["measured"])
    return {
        "misses": misses,
        "miss_share": share,
        "reading": "reports" if share <= MISSES_AT_MOST else "misses",
    }


def _credit(real: dict) -> dict:
    """The credit reading: of the real fixes whose cycle archy had not already set
    aside, how many leave the import they removed reported as an edge of a cycle
    that can fail at import time."""
    if real["creditable"] < MIN_CREDITABLE:
        return {"reading": "inconclusive"}
    return {
        "kept_share": real["kept_share"],
        "still_share": real["still_share"],
        "labelled_share": real["labelled_share"],
        "reading": "credited" if real["kept_share"] <= KEPT_AT_MOST else "not_credited",
        "label": "in_use" if real["labelled_share"] >= LABEL_AT_LEAST else "rare",
    }


def _specific(real: dict, control: dict) -> bool | None:
    """Whether real fixes are detected enough more often than controls for
    "detected" to say something about the fix; None when a share is missing."""
    shares = (real["detected_share"], control["detected_share"])
    if None in shares:
        return None
    return round(shares[0] - shares[1], 4) >= SPECIFIC_AT_LEAST


def _artifacts(by_project: dict[str, list[dict]], real: dict) -> list[str]:
    """Numbers that look like a fault of the harness, to be explained before any
    reading is believed."""
    found = []
    for project, rows in sorted(by_project.items()):
        results = {outcome(row) for row in rows}
        if results == {"unmeasured"}:
            found.append(f"{project}: every commit is unmeasured")
        elif len(rows) >= 3 and len(results) == 1:
            found.append(f"{project}: all {len(rows)} commits are {results.pop()}")
    if real["detected_share"] in (0.0, 1.0):
        found.append(f"detected share of real fixes is exactly {real['detected_share']}")
    return found


def _by_project(real: list[tuple[str, dict]]) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for name, row in real:
        found.setdefault(name.split("@")[0], []).append(row)
    return dict(sorted(found.items()))


def _groups(rows: dict[str, dict], kinds: dict[str, str]) -> dict:
    """The rows by what they are: the focused fix commits by label and, for the
    real fixes, by repository; the wide fix commits; the controls."""
    fixes = {name: row for name, row in rows.items() if not row["control"]}
    labelled = [(name, row, kinds[name]) for name, row in fixes.items() if focused(row)]
    return {
        "by_kind": {kind: [row for _, row, given in labelled if given == kind] for kind in KINDS},
        "by_project": _by_project([(name, row) for name, row, given in labelled if given == REAL]),
        "wide": [row for row in fixes.values() if not focused(row)],
        "control": [row for row in rows.values() if row["control"]],
    }


def _readings(real: dict, complete: bool) -> dict:
    """The two readings, withheld until every sampled commit has a row."""
    if not complete:
        return {"detection": {"reading": "withheld"}, "credit": {"reading": "withheld"}}
    return {"detection": _detection(real), "credit": _credit(real)}


def report(rows: dict[str, dict], kinds: dict[str, str]) -> dict:
    """The numbers the pre-registration names. `kinds` is the label of each focused
    fix commit. The readings are on the commits labelled `REAL`."""
    groups = _groups(rows, kinds)
    tallies = {kind: _tally(found) for kind, found in groups["by_kind"].items()}
    real = tallies.pop(REAL)
    control = _tally(groups["control"])
    return {
        "sampled": len(units()),
        "rows": len(rows),
        "complete": len(rows) == len(units()),
        "real": real,
        "other_kinds": tallies,
        "wide": _tally(groups["wide"]),
        "control": control,
        "by_project": {name: _tally(found) for name, found in groups["by_project"].items()},
        "specific": _specific(real, control),
        "artifacts": _artifacts(groups["by_project"], real),
        "paper": {"pylint_reported": "14 of 30", "pylint_cleared": "4 of 30"},
        **_readings(real, len(rows) == len(units())),
    }


# --- stages --------------------------------------------------------------------------


def _ledger() -> Ledger:
    return Ledger(STATE / "ledger.jsonl")


def _record(ledger: Ledger, unit: dict, identity: dict) -> str:
    """One ledger row for the commit. A refusal, a crash or a timeout of archy is a
    result and is "ok"; an exception here is an "error" row and is tried again."""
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


def _report_stage() -> None:
    ledger = _ledger()
    rows = {key(unit): row for unit in units() if (row := ledger.get(key(unit)))}
    print(json.dumps(report(rows, labels()), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["sample", "run", "report"])
    stage = parser.parse_args().stage
    {"sample": _sample_stage, "run": run, "report": _report_stage}[stage]()


if __name__ == "__main__":
    main()
