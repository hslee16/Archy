#!/usr/bin/env python
"""Does `archy cycles` report a circular import before its fix, and stop after (#1262)?

The pre-registration is `docs/research/CYCLE_FIX_PREREG.md`; nothing here decides
what a number means. The sample is, for each bench repository other than archy, the
newest 20 first-parent commits with one parent whose message names a circular
import and whose diff deletes an import line under the source directory, less a
change landed twice, plus one control commit for each of those that deletes few
import lines. It is fixed in
`bench/cycle_fix_sample.json`, and each of the fix commits that carry a claim has
a label in `bench/cycle_fix_labels.json`, both written before any scan.

For each commit `archy cycles` is run on the parent and on the commit, with and
without the imports under `if TYPE_CHECKING:`, and the row keeps the four scans.
`report` reads from them whether a deleted import line was an edge of a reported
cycle, and whether archy still reports an import between the same two modules
as an edge that can fail at import time.

Usage:
    uv run python bench/cycle_fix.py sample     # rewrite the sample file from the clones
    uv run python bench/cycle_fix.py run        # resumes; one ledger row per commit
    uv run python bench/cycle_fix.py report

No agent time is spent. `run` exits 1 when a commit is left with an error and 130
when interrupted; run it again for both.

archy:owns        Wanted, deleted_imports, doubted, focused, in_a_cycle,
                  internal_imports, key, labels, main, matching_commits, measure,
                  outcome, pairs, projects, report, run, sample, scan, units
archy:gates       exit 1 (hardcoded), exit 130 (hardcoded),
                  non-zero exit (param:identity), non-zero exit (param:kinds)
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
from pydantic import BaseModel, ConfigDict

STATE = REPO_ROOT / "bench" / "cache" / "cycle_fix"
CLONES = REPO_ROOT / "bench" / "repo_cache"
SAMPLE = REPO_ROOT / "bench" / "cycle_fix_sample.json"
LABELS = REPO_ROOT / "bench" / "cycle_fix_labels.json"
TRACE = REPO_ROOT / "bench" / "cycle_fix_trace.json"

# What a commit message must say, and what its diff must delete, to be sampled.
MESSAGE = "circular import|import cycle|cyclic import|circular dependenc"
IMPORT_LINE = re.compile(r"^\s*(from\s+\S+\s+import\b|import\s+\S)")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? ")
PER_PROJECT = 20
# A commit deleting more import lines than this is reported apart and carries no
# claim: it would touch an edge of some cycle by chance.
FOCUSED_AT_MOST = 5
# How the diff is asked for, so that a setting of the machine does not change what
# is read: no quoted paths, no external tool, renames followed, the default
# algorithm, and the `a/` and `b/` prefixes.
QUOTING = ("-c", "core.quotepath=false")
DIFF = (
    *("diff", "--no-ext-diff", "--no-textconv", "-M", "--diff-algorithm=myers"),
    *("--src-prefix=a/", "--dst-prefix=b/", "-U0"),
)

# The label that makes a fix commit count toward the readings, and the bars.
REAL = "cycle_fix"
KINDS = (
    REAL,
    "fix_elsewhere",
    "preventive",
    "python2_implicit",
    "outside_scan",
    "not_static",
    "not_a_cycle_fix",
)
MIN_REAL = 20
MIN_CREDITABLE = 20
MISSES_AT_MOST = 0.05
KEPT_AT_MOST = 0.20
LABEL_AT_LEAST = 0.10
SPECIFIC_AT_LEAST = 0.10

REFUSAL_EXIT = 2
NOTHING_SCANNED = "0 internal modules scanned"
SCANS = ("parent", "parent_no_type_checking", "child", "child_no_type_checking")
# What archy had already said, on the parent, of an import a commit deletes; a fix
# gets no credit and no blame for an import archy had set aside.
ALREADY = ("parent_type_checking_only", "parent_labelled")
# What became of a deleted import that archy reported as able to fail. The most
# changed comes first, and a commit takes the first that any of its imports has.
FATES = ("gone", "gone_without_type_checking", "labelled", "kept")

Pair = tuple[str, str]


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


def _old_path(header: str, prefix: str) -> str | None:
    """The `.py` file a `--- ` line of the diff names, relative to the source
    directory; None for another kind of file and for a file the commit adds."""
    old = header[6:].split("\t")[0] if header.startswith("--- a/") else ""
    return old.removeprefix(prefix) if old.endswith(".py") else None


def deleted_imports(clone: Path, commit: str, src_dir: str) -> dict[str, list[int]]:
    """The import lines the commit deletes from `.py` files under `src_dir`: the
    file's path in the parent, relative to `src_dir`, and the lines' numbers there."""
    diff = _must(git("-C", str(clone), *QUOTING, *DIFF, f"{commit}^", commit, "--", src_dir))
    prefix = "" if src_dir == "." else src_dir.rstrip("/") + "/"
    found: dict[str, list[int]] = {}
    path, line, left = None, 0, 0
    for text in diff.splitlines():
        if left and text.startswith("-"):
            if path is not None and IMPORT_LINE.match(text[1:]):
                found.setdefault(path, []).append(line)
            line, left = line + 1, left - 1
        elif text.startswith("--- "):
            path = _old_path(text, prefix)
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


def _landed_once(project: dict, fixes: list[dict]) -> list[dict]:
    """`fixes` without a commit that lands a newer one's change again: the same
    subject line deleting import lines at the same line numbers of the same files
    (a reland after a revert)."""
    clone, seen, kept = CLONES / project["name"], set(), []
    for fix in fixes:
        subject = _must(git("-C", str(clone), "show", "-s", "--format=%s", fix["commit"])).strip()
        change = (subject, json.dumps(fix["deleted"], sort_keys=True))
        if change not in seen:
            seen.add(change)
            kept.append(fix)
    return kept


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
    lines it deletes; a commit that deletes none is not sampled, and of a change
    landed twice only the newer commit is. Then one control for each focused fix
    commit, where the history before it has one."""
    chosen = []
    for project in projects():
        newest = list(islice(_deleting(project, project["sha"], matching=True), PER_PROJECT))
        fixes = _landed_once(project, newest)
        taken: set[str] = set()
        controls = [_control_for(project, fix, taken) for fix in fixes if focused(fix)]
        chosen += fixes + [control for control in controls if control is not None]
    return chosen


def units() -> list[dict]:
    return json.loads(SAMPLE.read_text())["units"]


def labels() -> dict[str, str]:
    """The kind each focused fix commit was given by hand, from its message and diff."""
    return {name: entry["label"] for name, entry in json.loads(LABELS.read_text()).items()}


def doubted() -> frozenset[str]:
    """The focused fix commits whose label was given by the doubt rule."""
    entries = json.loads(LABELS.read_text())
    return frozenset(name for name, entry in entries.items() if entry["doubt"])


def internal_imports() -> dict[str, int | None]:
    """How many of the lines a focused commit deletes import a module of the
    project, as `bench/cycle_fix_trace.py` read it from the parent before any scan;
    None where the parent's file does not parse."""
    traced = json.loads(TRACE.read_text())["commits"]
    return {name: entry["internal"] for name, entry in traced.items()}


def key(unit: dict) -> str:
    return f"{unit['project']}@{unit['commit']}"


def focused(row: dict) -> bool:
    """Whether a commit (a sampled unit or its row) deletes few enough import lines."""
    return sum(len(lines) for lines in row["deleted"].values()) <= FOCUSED_AT_MOST


# --- one commit --------------------------------------------------------------------


class Wanted(BaseModel):
    """Which edges of a scan a row keeps: the ones that start in one of `files`
    (paths in the parent, relative to the scanned directory) or in one of
    `modules`. The modules follow an importing file the commit renames."""

    model_config = ConfigDict(frozen=True)

    files: frozenset[str] = frozenset()
    modules: frozenset[str] = frozenset()

    def edge(self, edge: dict) -> bool:
        return edge["path"] in self.files or edge["source"] in self.modules


def _kept_cycle(cycle: dict, wanted: Wanted) -> dict:
    """A reported cycle, with only the edges that are wanted."""
    edges = [
        {name: edge[name] for name in ("source", "target", "path", "lines", "deferred")}
        for edge in cycle["edges"]
        if wanted.edge(edge)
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


def scan(root: Path, wanted: Wanted, *, type_checking: bool = True) -> dict:
    """`archy cycles` on `root`: its cycles, or that it refused, crashed, ran out of
    time, found no module to scan or could not parse one of the wanted files."""
    flag = "--include-type-checking" if type_checking else "--exclude-type-checking"
    try:
        done = _archy("cycles", str(root), "--format", "json", flag)
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "reason": "archy cycles passed its time limit"}
    failure = _failure(done)
    if failure is not None:
        return failure
    printed = _printed(done.stdout)
    unparsed = sorted(set(printed["unparsed_files"]) & wanted.files)
    if unparsed:
        return {"status": "unparsed", "reason": ", ".join(unparsed)}
    return {"status": "ok", "cycles": [_kept_cycle(cycle, wanted) for cycle in printed["cycles"]]}


def _scans(clone: Path, ref: str, src_dir: str, wanted: Wanted) -> list[dict]:
    """Both scans of `src_dir` at `ref`: every import, then without the ones under
    `if TYPE_CHECKING:`."""
    with worktree_at(clone, ref) as tree:
        root = tree / src_dir
        if not root.is_dir():
            missing = {"status": "refused", "reason": f"{src_dir} is not in this commit"}
            return [missing, missing]
        return [scan(root, wanted), scan(root, wanted, type_checking=False)]


def _sources(scans: list[dict]) -> frozenset[str]:
    """The modules that start a kept edge in any of `scans`."""
    cycles = [cycle for done in scans for cycle in done.get("cycles", ())]
    return frozenset(edge["source"] for cycle in cycles for edge in cycle["edges"])


def measure(unit: dict, identity: dict) -> dict:
    """The cycles archy reports on the parent and on the commit, each with and
    without the imports under `if TYPE_CHECKING:`. The commit's scans also keep the
    edges of the modules that started an edge in the parent's."""
    project = next(p for p in projects() if p["name"] == unit["project"])
    clone = CLONES / unit["project"]
    files = frozenset(unit["deleted"])
    parent = _scans(clone, f"{unit['commit']}^", project["src_dir"], Wanted(files=files))
    wanted = Wanted(files=files, modules=_sources(parent))
    child = _scans(clone, unit["commit"], project["src_dir"], wanted)
    return {
        "archy": identity,
        "control": unit.get("control", False),
        "deleted": unit["deleted"],
        "internal": internal_imports().get(key(unit)),
        **dict(zip(SCANS, [*parent, *child], strict=True)),
    }


def _reported(done: dict) -> dict[Pair, bool]:
    """Each edge of a reported cycle as (importing module, imported module), and
    whether archy says it can fail at import time: its cycle is marked
    `import_time` and the edge is not marked `deferred`."""
    found: dict[Pair, bool] = {}
    for cycle in done["cycles"]:
        for edge in cycle["edges"]:
            pair = (edge["source"], edge["target"])
            found[pair] = found.get(pair, False) or (cycle["import_time"] and not edge["deferred"])
    return found


def _hits(row: dict) -> list[Pair]:
    """The pairs of modules (importing, imported) of the edges of a cycle reported on
    the parent that a deleted import line is one of the lines of."""
    pairs = set()
    for cycle in row["parent"]["cycles"]:
        for edge in cycle["edges"]:
            if set(edge["lines"]) & set(row["deleted"].get(edge["path"], ())):
                pairs.add((edge["source"], edge["target"]))
    return sorted(pairs)


def _before(row: dict, pair: Pair) -> str | None:
    """What archy had already said of a reported edge on the parent: that it is an
    edge of a cycle only through a type-checking import, or that it cannot fail at
    import time. None when it reported the edge as able to fail."""
    eager = _reported(row["parent_no_type_checking"]).get(pair)
    if eager is None:
        return "parent_type_checking_only"
    return None if eager else "parent_labelled"


def _fate(row: dict, pair: Pair) -> str:
    """What archy says, on the commit, of an import between the same two modules in
    the same direction."""
    if pair not in _reported(row["child"]):
        return "gone"
    eager = _reported(row["child_no_type_checking"]).get(pair)
    if eager is None:
        return "gone_without_type_checking"
    return "kept" if eager else "labelled"


def _together(row: dict, pair: Pair) -> int:
    """The size of the cycle that holds both modules on the commit; 0 for none."""
    cycles = row["child"]["cycles"]
    return next((len(c["modules"]) for c in cycles if set(pair) <= set(c["modules"])), 0)


def pairs(row: dict) -> list[dict]:
    """Each reported edge of a measured commit: what archy had said of it on the
    parent, what it says on the commit, and the cycle its two modules are in there."""
    return [
        {
            "source": pair[0],
            "target": pair[1],
            "before": _before(row, pair),
            "fate": _fate(row, pair),
            "cycle_size_after": _together(row, pair),
        }
        for pair in _hits(row)
    ]


def _first(order: tuple[str, ...], found: set[str | None]) -> str:
    return next(name for name in order if name in found)


def outcome(row: dict) -> str:
    """One of: "unmeasured" (one of the four scans is not "ok"); "undetected" (no
    deleted import line was an edge of a cycle reported on the parent); one of
    `ALREADY` when archy had set every reported edge aside on the parent; else the
    first of `FATES` that any edge it had reported as able to fail came to."""
    if any(row[name]["status"] != "ok" for name in SCANS):
        return "unmeasured"
    found = pairs(row)
    if not found:
        return "undetected"
    fates = {pair["fate"] for pair in found if pair["before"] is None}
    if fates:
        return _first(FATES, fates)
    return _first(ALREADY, {pair["before"] for pair in found})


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
        "kept_share": _share(counts["kept"], creditable),
        "gone_share": _share(counts["gone"], creditable),
        "labelled_share": _share(counts["labelled"], creditable),
        "outcomes": dict(sorted(counts.items())),
    }


def _missed(tally: dict) -> tuple[int, float | None]:
    misses = tally["measured"] - tally["detected"]
    return misses, _share(misses, tally["measured"])


def _detection(real: dict, sure: dict) -> dict:
    """The detection reading, on the measured commits labelled as real cycle fixes.
    `sure` is those labelled without doubt: a doubtful commit that archy reports
    would hide a miss among them, so the larger of the two shares is the one read."""
    if real["measured"] < MIN_REAL:
        return {"reading": "inconclusive"}
    (misses, share), (sure_misses, sure_share) = _missed(real), _missed(sure)
    worst = max(share, sure_share or 0.0)
    return {
        "misses": misses,
        "miss_share": share,
        "misses_without_doubt": sure_misses,
        "miss_share_without_doubt": sure_share,
        "reading": "reports" if worst <= MISSES_AT_MOST else "misses",
    }


def _credit(real: dict) -> dict:
    """The credit reading: of the real fixes that removed an import archy reported
    as able to fail, how many leave every such import reported the same way."""
    if real["creditable"] < MIN_CREDITABLE:
        return {"reading": "inconclusive"}
    return {
        "kept_share": real["kept_share"],
        "labelled_share": real["labelled_share"],
        "reading": "credited" if real["kept_share"] <= KEPT_AT_MOST else "not_credited",
        "label": "in_use" if real["labelled_share"] >= LABEL_AT_LEAST else "rare",
    }


def _specific(real: dict, control: dict) -> bool | None:
    """Whether real fixes are detected enough more often than their own controls
    for "detected" to say something about the fix; None when a share is missing."""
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


def _group(name: str, row: dict, kinds: dict[str, str]) -> str:
    """What a row is: "control", "wide", or the label of a focused fix commit."""
    if row["control"]:
        return "control"
    if not focused(row):
        return "wide"
    if kinds[name] not in KINDS:
        raise SystemExit(f"{name} has the label {kinds[name]!r}, which is not one of {KINDS}")
    return kinds[name]


def _paired() -> dict[str, str]:
    """The key of each sampled fix commit's control, by the fix's key."""
    drawn = [unit for unit in units() if unit.get("control")]
    return {key({**unit, "commit": unit["for"]}): key(unit) for unit in drawn}


def _not_ok(row: dict) -> dict[str, str]:
    """Why a commit is unmeasured: each scan that is not "ok", with what it said."""
    failed = {name: row[name] for name in SCANS if row[name]["status"] != "ok"}
    return {name: f"{done['status']}: {done.get('reason', '')}" for name, done in failed.items()}


def _commit(name: str, group: str, row: dict, doubt: bool) -> dict:
    """One line of the report's table of commits."""
    result = outcome(row)
    return {
        "commit": name,
        "group": group,
        "doubt": doubt,
        "outcome": result,
        "pairs": [] if result == "unmeasured" else pairs(row),
        "unmeasured": _not_ok(row),
    }


def _identities(rows: dict[str, dict]) -> list[dict]:
    """The archy that wrote the rows: one, unless the ledger was mixed."""
    found: list[dict] = []
    for row in rows.values():
        if row["archy"] not in found:
            found.append(row["archy"])
    return found


def _readings(real: dict, sure: dict, compared: dict) -> dict:
    """The two readings and whether "detected" is specific to a fix."""
    return {
        "detection": _detection(real, sure),
        "credit": _credit(real),
        "specific": _specific(real, compared),
    }


WITHHELD = {
    "detection": {"reading": "withheld"},
    "credit": {"reading": "withheld"},
    "specific": None,
}


def _by_project(names: list[str], rows: dict[str, dict]) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for name in names:
        found.setdefault(name.split("@")[0], []).append(rows[name])
    return dict(sorted(found.items()))


def _names_by_group(rows: dict[str, dict], kinds: dict[str, str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {group: [] for group in (*KINDS, "wide", "control")}
    for name, row in rows.items():
        found[_group(name, row, kinds)].append(name)
    return found


def _own_controls(real: list[str], rows: dict[str, dict]) -> dict[str, list[dict]]:
    """The rows of the controls that were drawn for the real fixes, and the rest.
    Of the first, "compared" are the ones that delete an import of a module of the
    project: a real fix always does, and a control that deletes only imports of
    other libraries could never be detected."""
    control_of = _paired()
    own = [control_of[name] for name in real if control_of.get(name) in rows]
    others = [row for name, row in rows.items() if row["control"] and name not in own]
    compared = [rows[name] for name in own if rows[name]["internal"]]
    return {"own": [rows[name] for name in own], "compared": compared, "others": others}


def report(
    rows: dict[str, dict], kinds: dict[str, str], doubt: frozenset[str] = frozenset()
) -> dict:
    """The numbers the pre-registration names, and every commit with its outcome.
    `kinds` is the label of each focused fix commit and `doubt` names the ones
    labelled by the doubt rule. The readings are on the commits labelled `REAL`,
    and their controls are the ones "specific" compares."""
    names = _names_by_group(rows, kinds)
    tallies = {group: _tally([rows[name] for name in found]) for group, found in names.items()}
    real, by_project = tallies.pop(REAL), _by_project(names[REAL], rows)
    controls = {name: _tally(found) for name, found in _own_controls(names[REAL], rows).items()}
    sure = _tally([rows[name] for name in names[REAL] if name not in doubt])
    complete = len(rows) == len(units())
    table = [
        _commit(name, group, rows[name], name in doubt)
        for group, found in names.items()
        for name in found
    ]
    return {
        "sampled": len(units()),
        "rows": len(rows),
        "complete": complete,
        "archy": _identities(rows),
        "real": real,
        "real_without_doubt": sure,
        "wide": tallies.pop("wide"),
        "control": tallies.pop("control"),
        "control_of_real": controls["own"],
        "control_of_real_compared": controls["compared"],
        "control_of_other_kinds": controls["others"],
        "other_kinds": tallies,
        "by_project": {name: _tally(found) for name, found in by_project.items()},
        "artifacts": _artifacts(by_project, real),
        "paper": {"pylint_reported": "14 of 30", "pylint_cleared": "4 of 30"},
        "commits": sorted(table, key=lambda line: line["commit"]),
        **(_readings(real, sure, controls["compared"]) if complete else WITHHELD),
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
    print(json.dumps(report(rows, labels(), doubted()), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["sample", "run", "report"])
    stage = parser.parse_args().stage
    {"sample": _sample_stage, "run": run, "report": _report_stage}[stage]()


if __name__ == "__main__":
    main()
