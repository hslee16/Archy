"""Mutation-test archy: which changes to `src/` does NO test notice?

A surviving mutation is a place the suite cannot fail. That is the EMPIRICAL
version of the question a reading pass can only guess at: not "does this test
look weak" but "is there any test at all that this break would trip".

🔴 IT EXISTS BECAUSE READING WAS NOT ENOUGH, IN BOTH DIRECTIONS. A suite-wide
audit by inspection produced roughly twenty candidates. Running them found two
real gaps nobody had noticed (#438) and DISPROVED two confident claims: the
scan reported `DEFAULT_MAX_MODULES = 1` and an edge-dropping `graph_to_dict` as
green repo-wide, and they fail 170 and 4 tests respectively. Half the value here
is refuting findings, not producing them.

Two-stage for speed: run the tests `archy affected` names for the mutated file
first, and only if those pass run the whole suite to confirm nothing else catches
it. The selection is static, so the full run is what decides a survivor.

A mutant is NOT MEASURED, never killed or survived, when `archy affected` fails or
names no test file, when its selection does not pass on the unmutated tree, or when
pytest ends in anything but passed (0), failed (1) or interrupted, as by a
collection error (2). A mutation that changed nothing is NOT APPLIED. Either one
makes the run exit 1. The operators are listed in `bench/_mutants.py`.

    uv run python bench/mutate.py 60          # sample 60 mutations
    uv run python bench/mutate.py 60 7        # ... with seed 7
    uv run python bench/mutate.py --since origin/main   # only lines this branch changed
    uv run python bench/mutate.py --files src/archy/headers.py   # only these files
    uv run python bench/mutate.py --functions build_graph        # only inside those functions

`--since REF` and `--files` run every mutant they reach, with no sampling unless
`N` is also given, so a refactor's tests can be checked in one command (#894).
`--since` reaches only lines the working tree changed relative to REF
(`git diff -U0`); a file added since REF counts whole (untracked files are not in
that diff), a deleted line counts for nothing. Each surviving mutation prints the
lines before and after, so an equivalent mutant can be recognised by eye.

Not wired into CI. Each surviving mutation costs a full suite run, so this is a
tool to reach for when auditing a test file or before trusting a gate, not a
gate itself. A kill-rate threshold would need pre-registering rather than
fitting to whatever today's number happens to be.

archy:owns        Unmeasured, candidates, changed_lines, main, run, run_capturing
archy:gates       non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import ast
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import suppress
from fnmatch import fnmatch
from pathlib import Path

from _mutants import Mutant, NotApplied, apply, mutants

SRC = Path("src/archy")
TESTS = Path("tests")

# One fact, one place: the baseline gates and the per-mutation runs must stay the
# same invocation, or a flag added to one silently measures something different
# from the other.
FULL_SUITE = ["uv", "run", "pytest", "-x", "-q"]
FULL_SUITE_TIMEOUT = 900
# Quiet mode prints one test file per line, and nothing when it resolved nothing.
AFFECTED = ["uv", "run", "archy", "affected", ".", "--quiet"]

# pytest's closing line ("3 passed in 0.12s", "1 error in 0.30s"), present whenever it ran.
_PYTEST_SUMMARY = re.compile(r"\bin \d+(?:\.\d+)?s\b")

_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


def changed_lines(ref: str) -> dict[Path, set[int]]:
    """0-based line numbers under `SRC` the working tree changed relative to `ref`.

    Read from `git diff -U0`, so only added or rewritten lines are named: a deleted
    line leaves nothing to mutate, and a new file is named whole. Raises ValueError
    when git cannot compare with `ref`, never an empty answer a clean branch would
    also give.
    """
    proc = subprocess.run(
        ["git", "diff", "-U0", "--no-color", ref, "--", str(SRC)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"git cannot compare with {ref!r}: {proc.stderr.strip()}")
    found: dict[Path, set[int]] = {}
    current: set[int] = set()
    for line in proc.stdout.splitlines():
        if line.startswith("+++ "):
            # A deleted file is `+++ /dev/null` with `+0,0` hunks: it adds no lines.
            current = found.setdefault(Path(line[6:]), set())
        elif hunk := _HUNK.match(line):
            start, count = int(hunk.group(1)), int(hunk.group(2) or "1")
            current.update(range(start - 1, start - 1 + count))
    return {path: lines for path, lines in found.items() if lines}


def _file_candidates(path: Path, wanted: set[int] | None) -> list[Mutant]:
    """The mutants of one file, or only those touching a line of `wanted` (0-based)."""
    found = mutants(path, path.read_text(encoding="utf-8"))
    if wanted is None:
        return found
    return [m for m in found if not wanted.isdisjoint(range(m.line, m.last + 1))]


def candidates(only: dict[Path, set[int]] | None = None) -> list[Mutant]:
    """Every mutant under `SRC`, or only those on lines `only` names (path -> 0-based lines)."""
    paths = [p for p in sorted(SRC.rglob("*.py")) if only is None or p in only]
    return [
        c for path in paths for c in _file_candidates(path, None if only is None else only[path])
    ]


def _environment() -> dict[str, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPYCACHEPREFIX", None)  # caches outside SRC would escape the purge
    return env


def run(cmd: list[str], timeout: int) -> str:
    """`"pass"`, `"fail"`, `"timeout"`, or `"exit N"` for a run that tested nothing.

    pytest exits 1 for a failed test and 2 when interrupted, which is how a mutant
    that breaks an import ends. Anything else (no tests collected, a usage or
    internal error, death by signal) says nothing about the mutant, and neither
    does a 1 or 2 without pytest's closing summary line: that is `uv` failing
    before pytest started.

    A timeout is NOT a catch, and folding it into one would make every number
    here flatter than the truth: a suite that did not finish because the machine
    was busy would silently suppress a real survivor. It gets its own bucket so
    an inconclusive run looks inconclusive.
    """
    return run_capturing(cmd, timeout)[0]


def run_capturing(cmd: list[str], timeout: int) -> tuple[str, str]:
    """`run`'s verdict, and the first line pytest reported as FAILED ("" if none)."""
    # Its own process group: `uv run` has pytest as a child, and killing only
    # `uv` would leave that running against the next mutant (#1059).
    with (
        tempfile.TemporaryFile("w+", encoding="utf-8") as out,
        subprocess.Popen(
            cmd,
            stdout=out,
            stderr=subprocess.DEVNULL,
            env=_environment(),
            start_new_session=True,
        ) as proc,
    ):
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return "timeout", ""
        finally:
            # Also reached by Ctrl-C, which a separate group does not receive.
            _kill_group(proc)
        out.seek(0)
        text = out.read()
        failed = next((ln for ln in text.splitlines() if ln.startswith("FAILED ")), "")
    verdict = {0: "pass", 1: "fail", 2: "fail"}.get(code, f"exit {code}")
    if verdict == "fail" and not _PYTEST_SUMMARY.search(text):
        # `uv` exits 1 or 2 itself (no environment, a broken lock file) before pytest
        # starts; with no pytest summary line that is not a mutant being caught.
        verdict = f"exit {code}"
    return verdict, failed.removeprefix("FAILED ").split(" - ")[0]


def _kill_group(proc: subprocess.Popen) -> None:
    """Kill the child and everything it started. Harmless once they have all exited."""
    if sys.platform == "win32":
        proc.kill()  # no process groups to signal; descendants may outlive it
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)


def _exit_on_termination() -> None:
    """Turn SIGTERM and SIGHUP into `SystemExit`, so the `finally` blocks run.

    The suite is in its own process group, which a signal sent to this one does
    not reach; dying on the spot would leave it running with no timeout. An
    ignored signal stays ignored, so `nohup` keeps working. After the first
    one, further ones are ignored: a second would cut the cleanup short.
    """
    numbers = [  # Windows has no SIGHUP
        number
        for name in ("SIGTERM", "SIGHUP")
        if (number := getattr(signal, name, None)) is not None
        and signal.getsignal(number) != signal.SIG_IGN
    ]

    def leave(number: int, _frame: object) -> None:
        for other in numbers:
            signal.signal(other, signal.SIG_IGN)
        raise SystemExit(128 + number)

    for number in numbers:
        signal.signal(number, leave)


def _drop_bytecode() -> None:
    """Remove every cached bytecode directory under `SRC`.

    Python trusts a `.pyc` whose source has the same size and the same mtime to
    the second. A `==` -> `!=` mutant keeps the size, so bytecode compiled from
    one version could be imported for the next while `git diff` reads clean.
    """
    for cache in SRC.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def _write_source(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    _drop_bytecode()


def _clean_tree() -> bool:
    """Is `src/` free of uncommitted changes?

    A crashed earlier run leaves a mutation on disk, and this harness would then
    treat that mutated file as the original and restore it, making the damage
    permanent relative to git. Refusing to start is the only cheap defence, and
    it also catches two runs overlapping.
    """
    # `git diff` compares the index with the tree: a change that is staged, or a new
    # file, would pass it. `status` names both.
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", str(SRC)],
        capture_output=True,
        text=True,
    )
    return status.returncode == 0 and not status.stdout.strip()


def _refusal() -> str | None:
    """Why no mutation result could be trusted, or `None` when one could.

    🔴 BASELINE FIRST, OR EVERY NUMBER IS FLATTERING. `run` reports a failing
    suite as "the mutation was caught", so one pre-existing failure would mark
    every mutation in reach as caught and the kill rate would read high for
    the worst possible reason.
    """
    if not _clean_tree():
        return (
            f"# refusing to run: {SRC} has uncommitted changes.\n"
            "# a mutation left by a crashed run would be restored AS the original."
        )
    print("# baseline: running the suite unmutated ...", flush=True)
    _drop_bytecode()
    if run(FULL_SUITE, FULL_SUITE_TIMEOUT) != "pass":
        return "# refusing to run: the suite is not green before any mutation."
    return None


class Unmeasured(Exception):
    """Why nothing can be said about the mutants of a file."""


def _is_test_file(path: Path) -> bool:
    """A file pytest would collect from; `affected` also names helpers under `tests/`."""
    return path.resolve().is_relative_to(TESTS.resolve()) and (
        fnmatch(path.name, "test_*.py") or fnmatch(path.name, "*_test.py")
    )


def _affected_tests(path: Path) -> list[str]:
    """The test files `archy affected` names for `path`; never an empty list."""
    try:
        proc = subprocess.run(
            [*AFFECTED, str(path)],
            capture_output=True,
            text=True,
            check=False,
            env=_environment(),
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise Unmeasured("archy affected timed out") from exc
    said = proc.stderr.strip()
    if proc.returncode != 0:
        raise Unmeasured(f"archy affected exited {proc.returncode}: {said}")
    found = sorted({line for line in proc.stdout.splitlines() if _is_test_file(Path(line))})
    if not found:
        raise Unmeasured(f"archy affected named no test file. {said}".strip())
    return found


def _selection(path: Path) -> list[str] | str:
    """The affected tests, proven green on the unmutated tree, or why there are none.

    Call it only while `src` is unmutated. A selection that already fails (a test
    that needs the rest of the suite, say) would count every mutant as killed.
    """
    try:
        tests = _affected_tests(path)
    except Unmeasured as exc:
        return str(exc)
    print(f"# {path}: baseline of {len(tests)} affected test file(s) ...", flush=True)
    _drop_bytecode()
    verdict = run([*FULL_SUITE, *tests], FULL_SUITE_TIMEOUT)
    if verdict != "pass":
        return f"the affected tests do not pass unmutated ({verdict})"
    return tests


def _verdict(tests: list[str]) -> tuple[str, str]:
    """The affected tests first, then the whole suite if those pass; and the test that failed."""
    verdict, killer = run_capturing([*FULL_SUITE, *tests], FULL_SUITE_TIMEOUT)
    if verdict == "pass":
        verdict, killer = run_capturing(FULL_SUITE, FULL_SUITE_TIMEOUT)
    return verdict, killer


_OUTCOMES = {"pass": "SURVIVED", "fail": "KILLED", "timeout": "TIMEOUT"}


def _try(mutant: Mutant, tests: list[str] | str) -> tuple[str, str]:
    """One mutant's outcome and what to say about it; the file is left as it was."""
    original = mutant.path.read_text(encoding="utf-8")
    try:
        changed = apply(original, mutant)
    except NotApplied as exc:
        return "NOT APPLIED", str(exc)
    if isinstance(tests, str):
        return "NOT MEASURED", tests
    try:
        # The mutating write lives INSIDE the try, so an interrupt between
        # writing and testing still reaches the restore below. Outside it,
        # a Ctrl-C in that window left the tree corrupted.
        _write_source(mutant.path, changed)
        verdict, killer = _verdict(tests)
    finally:
        _write_source(mutant.path, original)
    if verdict not in _OUTCOMES:
        return "NOT MEASURED", f"pytest ended with {verdict}"
    if verdict == "fail":
        return "KILLED", killer or "an interrupted run (no FAILED line)"
    return _OUTCOMES[verdict], _diff(original, changed, mutant)


def _diff(original: str, changed: str, mutant: Mutant) -> str:
    """The lines the mutant touched, before and after."""
    last = mutant.last - mutant.old.count("\n") + mutant.new.count("\n")
    before = original.split("\n")[mutant.line : mutant.last + 1]
    after = changed.split("\n")[mutant.line : last + 1]
    return "\n".join(
        [f"          - {line.strip()[:84]}" for line in before]
        + [f"          + {line.strip()[:84]}" for line in after]
    )


def _report(mutant: Mutant, outcome: str, detail: str) -> None:
    """Say everything about a mutant; a caught one gets one line naming the test that failed."""
    head = f"{outcome:<9} {mutant.path}:{mutant.line + 1}  [{mutant.label}]"
    if outcome == "SURVIVED":
        print(f"{head}\n{detail}")
    elif outcome == "TIMEOUT":
        print(f"{head}  (not counted either way)")
    elif outcome == "KILLED":
        print(f"{head}  by {detail}")
    else:
        print(f"{head}  {detail}")


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mutate.py", description=__doc__.splitlines()[0])
    parser.add_argument(
        "n",
        nargs="?",
        type=int,
        help="mutations to sample (default 60; with --since or --files, all unless given)",
    )
    parser.add_argument("seed", nargs="?", type=int, default=1)
    parser.add_argument("--since", metavar="REF", help="only lines changed relative to REF")
    parser.add_argument("--files", nargs="+", type=Path, help="only these files")
    parser.add_argument(
        "--functions",
        nargs="+",
        metavar="NAME",
        help="only inside functions or methods with these names (intersected with the rest)",
    )
    return parser.parse_args(argv)


def _function_lines(path: Path, names: set[str]) -> tuple[set[int], set[str]]:
    """The 0-based lines inside functions named in `names`, and which names were found."""
    lines: set[int] = set()
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            found.add(node.name)
            lines.update(range(node.lineno - 1, (node.end_lineno or node.lineno)))
    return lines, found


def _narrow_to_functions(
    reach: dict[Path, set[int]] | None, names: set[str]
) -> dict[Path, set[int]]:
    """`reach` cut down to the bodies of functions called `names`.

    A name that matches nothing is refused, not reached as nothing.

    Silently reaching nothing would read as "no survivors", which a typo also
    produces, so every name must be found somewhere in the files in reach.
    """
    paths = sorted(SRC.rglob("*.py")) if reach is None else sorted(reach)
    narrowed: dict[Path, set[int]] = {}
    found: set[str] = set()
    for path in paths:
        inside, seen = _function_lines(path, names)
        found |= seen
        keep = inside if reach is None else inside & reach[path]
        if keep:
            narrowed[path] = keep
    if missing := sorted(names - found):
        raise ValueError(f"no function named {', '.join(missing)} in the files in reach")
    return narrowed


def _reach(args: argparse.Namespace) -> dict[Path, set[int]] | None:
    """The lines to mutate, or None for the whole of `SRC`."""
    reach = _file_reach(args)
    if args.functions:
        return _narrow_to_functions(reach, set(args.functions))
    return reach


def _file_reach(args: argparse.Namespace) -> dict[Path, set[int]] | None:
    """`_reach` before `--functions`."""
    if args.since is None and args.files is None:
        return None
    named = {Path(f) for f in args.files or ()}
    if args.since is not None:
        changed = changed_lines(args.since)
        return {p: ls for p, ls in changed.items() if p in named} if named else changed
    return {path: _every_line(path) for path in named}


def _every_line(path: Path) -> set[int]:
    """All line indexes of a file named with `--files`, which must be under `SRC`."""
    if not path.is_file() or not path.is_relative_to(SRC):
        raise ValueError(f"{path} is not a file under {SRC}")
    return set(range(len(path.read_text(encoding="utf-8").splitlines())))


def _measure(picks: list[Mutant]) -> Counter[str]:
    """Run every picked mutant, reporting as it goes; how many ended each way."""
    tally: Counter[str] = Counter()
    selections: dict[Path, list[str] | str] = {}
    for k, mutant in enumerate(picks, 1):
        if mutant.path not in selections:
            selections[mutant.path] = _selection(mutant.path)
        outcome, detail = _try(mutant, selections[mutant.path])
        tally[outcome] += 1
        _report(mutant, outcome, detail)
        if k % 10 == 0:
            print(f"# ... {k}/{len(picks)} done, {tally['SURVIVED']} survivors", flush=True)
    return tally


def main() -> int:
    _exit_on_termination()
    args = _arguments(sys.argv[1:])
    try:
        reach = _reach(args)
    except ValueError as exc:
        print(f"# refusing to run: {exc}")
        return 2

    if (refusal := _refusal()) is not None:
        print(refusal)
        return 2

    pool = candidates(reach)
    picks = list(pool)
    random.Random(args.seed).shuffle(picks)
    if reach is None or args.n is not None:
        picks = picks[: 60 if args.n is None else args.n]
    scope = "the whole of src" if reach is None else f"{len(reach)} file(s) in reach"
    print(f"# {len(picks)} mutations from {len(pool)} candidates in {scope}\n")

    tally = _measure(picks)
    print(
        f"\n# {tally['SURVIVED']} survived, {tally['KILLED']} caught, "
        f"{tally['TIMEOUT']} inconclusive, {tally['NOT MEASURED']} not measured, "
        f"{tally['NOT APPLIED']} not applied"
    )
    if not _clean_tree():
        print(f"# WARNING: {SRC} is dirty after the run; a restore did not complete.")
        return 1
    return 1 if tally["NOT MEASURED"] or tally["NOT APPLIED"] or tally["TIMEOUT"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
