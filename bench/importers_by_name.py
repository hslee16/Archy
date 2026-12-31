#!/usr/bin/env python
"""When a name leaves its module, does a list of its importers name what breaks (#1722)?

The pre-registration is `docs/research/IMPORTERS_BY_NAME_PREREG.md`; nothing here
decides what a number means. The sample is top-level names of archy's own
modules, fixed in `bench/importers_by_name_sample.json`. For each one, in a
checkout of archy that is used for nothing else:

1. the prototype lister (`bench/importers_lister.py`) and a word `grep` are run
   on the files as they are;
2. the name is taken away from its module (its definition is renamed, which is
   what every importer sees when a definition moves);
3. the type checker and the whole test suite are run, and each failure that
   names the missing name gives a broken place;
4. the checkout is put back.

Usage:
    uv run python bench/importers_by_name.py sample --tree DIR   # rewrite the sample file
    uv run python bench/importers_by_name.py run --tree DIR      # resumes; one ledger row a name
    uv run python bench/importers_by_name.py run --tree DIR --group pilot
    uv run python bench/importers_by_name.py report

No agent time is spent. `run` exits 1 when a name is left with an error and 130
when interrupted; run it again for both.

archy:owns        baseline, commit_of, failures, identity, key, main, measure, pool,
                  renamed, report, sample, sources, tested, typed, units
archy:gates       non-zero exit (config:before.values), non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from pathlib import Path

from _common import REPO_ROOT, git
from _supervise import Ledger, run_ledgered
from importers_lister import CERTAIN, LIKELY, Target, grepped, listed, module_of, statement

STATE = REPO_ROOT / "bench" / "cache" / "importers_by_name"
SAMPLE = REPO_ROOT / "bench" / "importers_by_name_sample.json"
SOURCE = "src/archy/"
SEED = 1722
SIZES = {"study": 30, "pilot": 5}
SUFFIX = "__moved"
# A test run that takes longer than this is a stall, tried again on the next run.
TEST_LIMIT_SECONDS = 3600

RECALL_AT_LEAST = Fraction(95, 100)
# The lister beats `grep` when it finds no smaller a share of the broken places
# than `grep` less this, and lists at most this share of what `grep` lists.
RECALL_GIVEN_UP = Fraction(2, 100)
LISTED_AT_MOST_OF_GREP = Fraction(1, 2)
# Fewer broken places than this over the sample, or fewer names where something
# broke, and nothing is read.
BROKEN_AT_LEAST = 50
NAMES_BROKEN_AT_LEAST = 10
# Fewer broken places than this that only the tests saw, and the study has not
# shown the list adds anything to the type checker.
BEYOND_AT_LEAST = 10
# A name the harness cannot measure (three runs, three errors) is given up and is
# in no number. With more of them than this the study reads nothing.
GIVEN_UP_AT_MOST = 3
# And as many whose rename stops the suite from starting (`aborted`). Three
# study names are known to before the run: `tests/conftest.py` imports them.
ABORTED_AT_MOST = 3


# --- the tree ------------------------------------------------------------------------


def _git(tree: Path, *args: str) -> str:
    done = git("-C", str(tree), *args)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {tree}: {done.stderr.strip()[-300:]}")
    return done.stdout


# The files a row's numbers come from: a change to any makes it another study's row.
PARTS = ("importers_by_name.py", "importers_lister.py", "_supervise.py")


def commit_of(tree: Path) -> dict:
    """Which archy the names are taken from: the commit of the run's checkout."""
    return {"commit": _git(tree, "rev-parse", "HEAD").strip()}


def identity(tree: Path) -> dict:
    """What wrote a row: the checkout's commit, and this harness with its lister.
    A row made before either file changed is another study's row."""
    made_by = hashlib.sha256()
    for part in PARTS:
        made_by.update(Path(__file__).with_name(part).read_bytes())
    return {**commit_of(tree), "harness": made_by.hexdigest()[:12]}


def sources(tree: Path) -> dict[str, str]:
    """Every tracked Python file of the tree, by its path."""
    paths = _git(tree, "ls-files", "*.py").split()
    return {path: (tree / path).read_text(encoding="utf-8") for path in paths}


def _clean(tree: Path) -> None:
    """Refuse a checkout with anything changed or added: a name left renamed by
    a run that was killed would break every later unit."""
    if _git(tree, "status", "--porcelain").strip():
        raise RuntimeError(f"{tree} has changed files; `git checkout -- .` it first")


def _restore(tree: Path) -> None:
    _git(tree, "checkout", "--", ".")
    for cache in (tree / "src").rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


# --- the sample ----------------------------------------------------------------------


DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _named(node: ast.stmt) -> tuple[str, str] | None:
    """The name a top-level statement gives, and which kind of statement it is."""
    if isinstance(node, DEFINITIONS):
        return node.name, "definition"
    plain = isinstance(node, ast.Assign) and len(node.targets) == 1
    if plain and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id, "assignment"
    return None


def _top_level(path: str, text: str) -> list[dict]:
    """The functions, classes and plainly assigned names at the top of one module,
    less a name given more than once and the dunder names."""
    given = [(node.lineno, _named(node)) for node in ast.parse(text).body]
    found = [(line, *named) for line, named in given if named is not None]
    once = Counter(name for _, name, _ in found)
    return [
        {"path": path, "module": module_of(path), "name": name, "kind": kind, "line": line}
        for line, name, kind in found
        if once[name] == 1 and not name.startswith("__")
    ]


WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _mentions(files: dict[str, str]) -> dict[str, set[str]]:
    """For each word, the files that have it."""
    found: dict[str, set[str]] = {}
    for path, text in files.items():
        for word in set(WORD.findall(text)):
            found.setdefault(word, set()).add(path)
    return found


def pool(files: dict[str, str]) -> list[dict]:
    """Every name that could be sampled, in a fixed order: one that another file
    has as a word. A name nobody else mentions breaks nothing and says nothing
    about either lister."""
    mentions = _mentions(files)
    names = [
        entry
        for path, text in sorted(files.items())
        if path.startswith(SOURCE)
        for entry in _top_level(path, text)
    ]
    return [entry for entry in names if mentions[entry["name"]] - {entry["path"]}]


def sample(files: dict[str, str]) -> dict[str, list[dict]]:
    """A fixed draw from the pool: the study's names, then the pilot's."""
    drawn = random.Random(SEED).sample(pool(files), sum(SIZES.values()))
    return {"study": drawn[: SIZES["study"]], "pilot": drawn[SIZES["study"] :]}


def units(group: str) -> list[dict]:
    return json.loads(SAMPLE.read_text())[group]


def key(unit: dict) -> str:
    return f"{unit['module']}:{unit['name']}"


# --- taking the name away ------------------------------------------------------------


def renamed(text: str, unit: dict) -> str:
    """The module's text with the name's definition renamed, and nothing else."""
    lines = text.split("\n")
    line = lines[unit["line"] - 1]
    word = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(unit['name'])}(?![A-Za-z0-9_])")
    changed, count = word.subn(unit["name"] + SUFFIX, line, count=1)
    if count != 1:
        raise ValueError(f"{key(unit)} is not defined on line {unit['line']} of {unit['path']}")
    return "\n".join([*lines[: unit["line"] - 1], changed, *lines[unit["line"] :]])


# --- what breaks ---------------------------------------------------------------------

DIAGNOSTIC = re.compile(r"^(?P<path>[^:\s]+\.py):(?P<line>\d+):\d+: error\[")
# A frame as Python prints it, and as pytest prints one of a module that failed
# to import while tests were collected (always its own short form, whatever --tb says).
FRAME = re.compile(
    r'File "(?P<path>[^"]+)", line (?P<line>\d+)|^(?P<short>[^\s:]+\.py):(?P<at>\d+): in ',
    re.MULTILINE,
)


def typed(tree: Path) -> list[list]:
    """The lines the type checker reports. The checkout is clean before a name is
    taken away, so every one is new. A checker that crashed says nothing, and
    that is an error of the run, never "nothing broke"."""
    done = subprocess.run(
        ["uv", "run", "ty", "check", "--output-format", "concise"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
        timeout=TEST_LIMIT_SECONDS,
    )
    if done.returncode not in (0, 1):
        raise RuntimeError(f"ty gave no verdict (exit {done.returncode}): {done.stderr[-300:]}")
    found = [DIAGNOSTIC.match(line) for line in done.stdout.splitlines()]
    return sorted([hit["path"], int(hit["line"])] for hit in found if hit)


# The line a traceback ends on, as Python prints it and as pytest prints the one of
# a module that failed to import (`E   ImportError: ...`), for the three errors a
# missing name raises.
OWN_ERROR = r"^(?:E\s+)?(?:[\w.]+\.)?(?:ImportError|AttributeError|NameError): .*"


def _names_the_missing(text: str, name: str) -> bool:
    """Whether a failure is the missing name itself: its own exception says so.
    A test that compares a value holding another process's "cannot import name"
    fails with an AssertionError that only quotes it, and that is collateral."""
    quoted = re.escape(name)
    said = (
        rf"cannot import name '{quoted}'",
        rf"has no attribute '{quoted}'",
        rf"does not have the attribute '{quoted}'",
        rf"name '{quoted}' is not defined",
    )
    return any(re.search(OWN_ERROR + pattern, text, re.MULTILINE) for pattern in said)


def _in_checkout(named: str, tree: Path) -> Path | None:
    """The frame's file when it is one of the checkout's own. A frame of generated
    code (`File "<string>"`) is no file, and the environment is not the checkout."""
    path = Path(os.path.normpath(tree / named))
    real = named[0] != "<" and path.is_relative_to(tree)
    return path if real and ".venv" not in path.parts else None


def _deepest(text: str, tree: Path) -> list | None:
    """The last frame of a traceback that is a file of the checkout itself."""
    inside = []
    for frame in FRAME.finditer(text):
        path = _in_checkout(frame["path"] or frame["short"], tree)
        if path is not None:
            inside.append([str(path.relative_to(tree)), int(frame["line"] or frame["at"])])
    return inside[-1] if inside else None


def failures(report: Path) -> list[str] | None:
    """The text of every failure and error of a test run; None when the run left
    no report to read (it never got as far as running a test)."""
    try:
        cases = list(ET.parse(report).getroot().iter("testcase"))
    except (OSError, ET.ParseError):
        return None
    found = [child for case in cases for child in case if child.tag in ("failure", "error")]
    return [f"{child.get('message', '')}\n{child.text or ''}" for child in found]


# Without it pytest runs no test at all once one test file fails to import, and
# a name imported at the top of a module would hide every other use from the tests.
EVERY_FILE = "--continue-on-collection-errors"


def _run_tests(tree: Path, report: Path) -> int:
    """The whole suite, in a process group of its own so that a stall is killed
    whole: a timeout on `uv run` alone leaves the Python under it running.
    Returns pytest's exit code."""
    command = ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "--tb=native", EVERY_FILE]
    running = subprocess.Popen(
        [*command, f"--junitxml={report}"],
        cwd=tree,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        return running.wait(timeout=TEST_LIMIT_SECONDS)
    except BaseException:
        # A timeout, or an interrupt of this run: the suite is in a session of
        # its own and would otherwise go on in a checkout the next run uses.
        os.killpg(running.pid, signal.SIGKILL)
        running.wait()
        raise


# pytest's exit codes for a run that ran to its end: no failure, some failure.
RAN = (0, 1)
# Its code when it could not start: here, `tests/conftest.py` no longer imports.
COULD_NOT_START = 4


def _suite(tree: Path) -> list[str] | None:
    """The failures of one whole run, or None when the suite could not start.
    A run that was killed or interrupted (any other exit code), and one that
    ended without the report its exit code promises, is an error of the harness:
    its name is tried again, and a part of a run is never read as the whole."""
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "report.xml"
        code = _run_tests(tree, report)
        texts = failures(report)
    if code == COULD_NOT_START and texts is None:
        return None
    if code not in RAN or texts is None:
        raise RuntimeError(
            f"the test run gave no verdict (exit {code}, report read: {texts is not None})"
        )
    return texts


def tested(tree: Path, name: str) -> dict:
    """What the test suite says: the places where the missing name itself was
    reached, and how many other failures there were (collateral, or a failure
    with no frame in the checkout). `aborted` when the suite could not start."""
    texts = _suite(tree)
    about = [text for text in texts or [] if _names_the_missing(text, name)]
    places = [place for place in (_deepest(text, tree) for text in about) if place is not None]
    return {
        "places": sorted(map(list, {tuple(place) for place in places})),
        "aborted": texts is None,
        "failures": len(texts or []),
        "about_the_name": len(about),
        "unplaced": len(about) - len(places),
    }


def baseline(tree: Path) -> dict:
    """The checkout before any name is taken away: it must be clean for both."""
    _clean(tree)
    by_test = tested(tree, "")
    return {"typed": typed(tree), "failures": by_test["failures"], "aborted": by_test["aborted"]}


# --- one name ------------------------------------------------------------------------


def _statements(files: dict[str, str], places: list[list]) -> list[list]:
    """Each place as the statement it belongs to."""
    parsed: dict[str, ast.Module | None] = {}
    found = set()
    for path, line in places:
        if path not in parsed:
            try:
                parsed[path] = ast.parse(files[path]) if path in files else None
            except (SyntaxError, ValueError):
                parsed[path] = None
        found.add((path, statement(parsed[path], line)))
    return sorted(map(list, found))


def measure(tree: Path, unit: dict, who: dict) -> dict:
    """One name's row: what each lister says of the files as they are, and what
    breaks when the name is gone. The checkout is put back whatever happens. The
    definition's own statement is no broken place: neither lister is given it."""
    _clean(tree)
    files = sources(tree)
    target = Target(unit["path"], unit["module"], unit["name"], unit["line"])
    row = {
        "archy": who,
        "listed": [list(place) for place in listed(files, target)],
        "grepped": [list(place) for place in grepped(files, target)],
    }
    try:
        (tree / unit["path"]).write_text(renamed(files[unit["path"]], unit), encoding="utf-8")
        by_type = typed(tree)
        by_test = tested(tree, unit["name"])
    finally:
        _restore(tree)
    [definition] = _statements(files, [[unit["path"], unit["line"]]])
    return {
        **row,
        "typed": [place for place in _statements(files, by_type) if place != definition],
        "tested": [place for place in _statements(files, by_test["places"]) if place != definition],
        "tests": {name: count for name, count in by_test.items() if name != "places"},
    }


# --- reading the rows ----------------------------------------------------------------


def _pairs(places: list[list]) -> set[tuple[str, int]]:
    return {(place[0], place[1]) for place in places}


def _sure(row: dict) -> set[tuple[str, int]]:
    """The listed places the bar is read on: the certain and the likely ones."""
    return _pairs([place for place in row["listed"] if place[3] in (CERTAIN, LIKELY)])


def _line(unit: dict, row: dict) -> dict:
    """One name: the broken places, and what each lister made of them."""
    by_type, by_test = _pairs(row["typed"]), _pairs(row["tested"])
    broken = by_type | by_test
    ours, theirs = _sure(row), _pairs(row["grepped"])
    outside = {place for place in broken if place[0] != unit["path"]}
    return {
        "name": key(unit),
        "kind": unit["kind"],
        "broken": len(broken),
        "only_tests_saw": len(by_test - by_type),
        "only_tests_saw_and_listed": len((by_test - by_type) & ours),
        "listed": len(ours),
        "listed_and_broken": len(ours & broken),
        "broken_outside": len(outside),
        "listed_and_broken_outside": len(ours & outside),
        "grepped": len(theirs),
        "grepped_and_broken": len(theirs & broken),
        "missed": sorted(map(list, broken - ours)),
        "missed_by_grep": sorted(map(list, broken - theirs)),
        "found_only_as_possible": len((broken - ours) & _pairs(row["listed"])),
        "tests": row["tests"],
    }


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _total(lines: list[dict], name: str) -> int:
    return sum(line[name] for line in lines)


def _recall(lines: list[dict]) -> tuple[Fraction, dict]:
    """The recall the bar is read on: the smaller of the share over every broken
    place and the share over those outside the module that defines the name. A
    use inside that module is found by matching the name and is repaired by one
    import, so it must not carry a list that misses the importers."""
    found, broken = _total(lines, "listed_and_broken"), _total(lines, "broken")
    apart = _total(lines, "listed_and_broken_outside"), _total(lines, "broken_outside")
    shares = [Fraction(found, broken)] + ([Fraction(*apart)] if apart[1] else [])
    return min(shares), {
        "recall_share": _share(found, broken),
        "recall_outside_share": _share(*apart),
    }


def _readings(lines: list[dict]) -> dict:
    """The two pre-registered readings, from the pooled counts. The bars are
    compared as exact fractions; the shares printed beside them are rounded."""
    broken, ours, theirs = (_total(lines, name) for name in ("broken", "listed", "grepped"))
    if not broken or not theirs:
        return {"recall": "nothing_broke", "against_grep": "nothing_broke"}
    read, shares = _recall(lines)
    by_grep = Fraction(_total(lines, "grepped_and_broken"), broken)
    keeps_up = Fraction(_total(lines, "listed_and_broken"), broken) >= by_grep - RECALL_GIVEN_UP
    short = Fraction(ours, theirs) <= LISTED_AT_MOST_OF_GREP
    return {
        **shares,
        "recall": "lists_what_breaks" if read >= RECALL_AT_LEAST else "misses",
        "grep_recall_share": _share(_total(lines, "grepped_and_broken"), broken),
        "listed_of_grepped": _share(ours, theirs),
        "precision": _share(_total(lines, "listed_and_broken"), ours),
        "grep_precision": _share(_total(lines, "grepped_and_broken"), theirs),
        "against_grep": "beats" if keeps_up and short else "does_not",
    }


def _floored(lines: list[dict]) -> dict:
    """The two readings, or `inconclusive` for both when the sample broke too
    little to read them. The shares are given either way."""
    read = _readings(lines)
    names = sum(line["broken"] > 0 for line in lines)
    enough = _total(lines, "broken") >= BROKEN_AT_LEAST and names >= NAMES_BROKEN_AT_LEAST
    if enough or "recall_share" not in read:
        return read
    return {**read, "recall": "inconclusive", "against_grep": "inconclusive"}


def _beyond(lines: list[dict]) -> dict:
    """The third reading: the broken places the type checker did not report, which
    are what a list adds for someone who already has the checker."""
    places = _total(lines, "only_tests_saw")
    listed = _total(lines, "only_tests_saw_and_listed")
    if places < BEYOND_AT_LEAST:
        return {"places": places, "listed": listed, "reading": "not_shown"}
    adds = Fraction(listed, places) >= RECALL_AT_LEAST
    reading = "adds_to_the_checker" if adds else "misses"
    return {
        "places": places,
        "listed": listed,
        **{"recall_share": _share(listed, places)},
        "reading": reading,
    }


def _measured(listed_units: list[dict], rows: dict[str, dict], gave_up: list[str]) -> dict:
    """Which names have a row, which were given up, and which of those with a row
    the tests said nothing of. A name with a row is not given up."""
    have = [unit for unit in listed_units if key(unit) in rows]
    lost = sorted(({key(unit) for unit in listed_units} - set(rows)) & set(gave_up))
    builds = [rows[key(unit)]["archy"] for unit in have]
    aborted = [key(unit) for unit in have if rows[key(unit)]["tests"]["aborted"]]
    few = len(lost) <= GIVEN_UP_AT_MOST and len(aborted) <= ABORTED_AT_MOST
    return {
        "names": len(listed_units),
        "rows": len(have),
        "gave_up": lost,
        "complete": len(have) + len(lost) == len(listed_units) and few,
        "archy": [build for index, build in enumerate(builds) if build not in builds[:index]],
        "tests_aborted": aborted,
    }


def _unbroken(lines: list[dict]) -> dict:
    """The names where nothing broke, and those of them whose tests failed all
    the same: something uses the name in a way this study cannot put on a line."""
    quiet = [line for line in lines if not line["broken"]]
    return {
        "names_where_nothing_broke": len(quiet),
        "failed_with_no_place": [line["name"] for line in quiet if line["tests"]["failures"]],
    }


COUNTS = ("broken", "only_tests_saw", "listed", "grepped", "found_only_as_possible")


def report(listed_units: list[dict], rows: dict[str, dict], gave_up: list[str] = ()) -> dict:
    """The numbers the pre-registration names, and every name with its counts.
    Until every name has a row, and unless one checkout and one harness wrote
    them all, only the count of rows is given. A name whose test
    run left no report is named and is in no number: what the tests would have
    said of it is not known. So is a name given up after the harness failed on it
    three times, and with more than three of those nothing is read. A name whose
    tests failed while neither the type checker nor a failure gave a place is
    named too: something uses it in a way this study cannot put on a line, and it
    counts as a name where nothing broke."""
    said = _measured(listed_units, rows, list(gave_up))
    if not said["complete"] or len(said["archy"]) != 1:
        return {**said, "reading": "withheld"}
    apart = said["tests_aborted"] + said["gave_up"]
    read = [unit for unit in listed_units if key(unit) not in apart]
    lines = [_line(unit, rows[key(unit)]) for unit in read]
    return {
        **said,
        **{name: _total(lines, name) for name in COUNTS},
        **_unbroken(lines),
        **_floored(lines),
        "where_something_broke": _floored([line for line in lines if line["broken"]]),
        "beyond_the_checker": _beyond(lines),
        "lines": lines,
    }


# --- stages --------------------------------------------------------------------------


def _ledger() -> Ledger:
    return Ledger(STATE / "ledger.jsonl")


def _rows(listed_units: list[dict]) -> dict[str, dict]:
    ledger = _ledger()
    return {key(unit): row for unit in listed_units if (row := ledger.get(key(unit)))}


def _sample_stage(args: argparse.Namespace) -> None:
    tree = Path(args.tree)
    _clean(tree)
    drawn = {"archy": commit_of(tree), **sample(sources(tree))}
    SAMPLE.write_text(json.dumps(drawn, indent=1) + "\n")
    print(f"{len(drawn['study'])} study and {len(drawn['pilot'])} pilot names written")


def _run_stage(args: argparse.Namespace) -> None:
    """Every name of the group, in the checkout the sample was drawn from, after
    a check that the checkout is clean for the type checker and the tests."""
    tree = Path(args.tree).resolve()
    pinned = json.loads(SAMPLE.read_text())["archy"]
    if commit_of(tree) != pinned:
        raise SystemExit(f"{tree} is not at {pinned['commit']}, where the sample was drawn")
    before = baseline(tree)
    if any(before.values()):
        raise SystemExit(f"{tree} is not clean before any name is taken away: {before}")
    run_ledgered(
        units(args.group),
        _ledger(),
        key=key,
        measure=lambda unit, who: measure(tree, unit, who),
        identity=lambda: identity(tree),
    )


GIVEN_UP_AFTER = 3


def _errors(wanted: list[str]) -> dict[str, list[str]]:
    """The errors the ledger holds for each name, in the order they were written."""
    path = STATE / "ledger.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    failed = [row for row in rows if row.get("status") == "error"]
    return {
        name: [str(row.get("error")) for row in failed if row.get("key") == name] for name in wanted
    }


def _report_stage(args: argparse.Namespace) -> None:
    """The report, with the last error of each name given up. A name is given up
    only after the run stage failed on it three times: the ledger has to show it."""
    listed_units = units(args.group)
    errors = _errors(args.gave_up)
    early = sorted(name for name, seen in errors.items() if len(seen) < GIVEN_UP_AFTER)
    if early:
        raise SystemExit(f"not given up, fewer than {GIVEN_UP_AFTER} error rows: {early}")
    said = report(listed_units, _rows(listed_units), args.gave_up)
    said["gave_up_errors"] = {name: errors[name][-1] for name in said["gave_up"]}
    print(json.dumps(said, indent=2, sort_keys=True))


STAGES = {"sample": _sample_stage, "run": _run_stage, "report": _report_stage}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(STAGES))
    parser.add_argument("--tree", help="a checkout of archy used for nothing else")
    parser.add_argument("--group", choices=sorted(SIZES), default="study")
    parser.add_argument("--gave-up", nargs="*", default=[], help="names with three error rows")
    args = parser.parse_args()
    if args.stage != "report" and args.tree is None:
        parser.error(f"`{args.stage}` needs --tree")
    STAGES[args.stage](args)


if __name__ == "__main__":
    main()
