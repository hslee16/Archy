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

Two-stage for speed: run the mutated module's own test file first, and only if
that passes run the whole suite to confirm nothing else catches it.

    uv run python bench/mutate.py 60          # sample 60 mutations
    uv run python bench/mutate.py 60 7        # ... with seed 7
    uv run python bench/mutate.py --since origin/main   # only lines this branch changed
    uv run python bench/mutate.py --files src/archy/headers.py   # only these files

`--since REF` and `--files` mutate every candidate line they reach, with no
sampling unless `N` is also given, so a refactor's tests can be checked in one
command (#894). `--since` reaches only lines the working tree changed relative to
REF (`git diff -U0`); a file added since REF counts whole (untracked files are not
in that diff), a deleted line counts for nothing. Each surviving mutation prints
the line before and after, so a no-op that survives is visible.

Not wired into CI. Each surviving mutation costs a full suite run, so this is a
tool to reach for when auditing a test file or before trusting a gate, not a
gate itself. A kill-rate threshold would need pre-registering rather than
fitting to whatever today's number happens to be.

archy:owns        candidates, changed_lines, main, run
archy:gates       non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import ast
import io
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tokenize
from contextlib import suppress
from pathlib import Path

SRC = Path("src/archy")
TESTS = Path("tests")

# Ordered: the first pattern that matches a line is the one applied. Each is a
# behaviour change no correct implementation should be indifferent to.
MUTATIONS: list[tuple[str, str, str]] = [
    (r"(?<![=!<>])== ", "!= ", "equality flipped"),
    (r" != ", " == ", "inequality flipped"),
    (r" >= ", " > ", "boundary loosened"),
    (r" <= ", " < ", "boundary loosened"),
    (r" and ", " or ", "and -> or"),
    (r"\bnot in\b", "in", "membership flipped"),
    (r"\bif not ", "if ", "guard removed"),
    (r"\breturn True\b", "return False", "return True -> False"),
    (r"\breturn False\b", "return True", "return False -> True"),
]

SKIP = re.compile(r"^\s*(#|from |import )")

# One fact, one place: the baseline gate and the per-mutation confirmation must
# stay the same invocation, or a flag added to one silently measures something
# different from the other.
FULL_SUITE = ["uv", "run", "pytest", "-x", "-q"]
FULL_SUITE_TIMEOUT = 900


def _prose_lines(source: str) -> set[int]:
    """0-based lines occupied by string literals or comments.

    Mutating an `and` inside a docstring changes nothing and no test can fail,
    so every such line reports as a survivor. The first run of this harness
    produced exactly one "survivor" and it was a sentence of English prose.
    """
    covered: set[int] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return covered
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            covered.update(range(node.lineno - 1, end))
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.STRING:
                covered.update(range(tok.start[0] - 1, tok.end[0]))
            elif tok.type == tokenize.COMMENT and tok.line.strip().startswith("#"):
                # Only a comment-only line is prose. Excluding trailing comments
                # too would drop `if x >= 1:  # why` from the candidate pool
                # entirely, which is real code and exactly the annotated,
                # decision-carrying kind worth mutating.
                covered.update(range(tok.start[0] - 1, tok.end[0]))
    except (tokenize.TokenError, IndentationError):
        pass
    return covered


def _first_mutation(line: str) -> tuple[str, str, str] | None:
    """The first of `MUTATIONS` that applies to `line`, if the line is code worth mutating."""
    if SKIP.search(line) or not line.strip():
        return None
    return next((m for m in MUTATIONS if re.search(m[0], line)), None)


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


def _file_candidates(path: Path, wanted: set[int] | None) -> list[tuple[Path, int, str, str, str]]:
    """The mutable lines of one file, or only those of `wanted` (0-based) when given."""
    source = path.read_text(encoding="utf-8")
    prose = _prose_lines(source)
    lines = enumerate(source.splitlines())
    reach = [(i, line) for i, line in lines if wanted is None or i in wanted]
    return [
        (path, i, *mutation)
        for i, line in reach
        if i not in prose and (mutation := _first_mutation(line))
    ]


def candidates(
    only: dict[Path, set[int]] | None = None,
) -> list[tuple[Path, int, str, str, str]]:
    """Every mutable line under `SRC`, or only the lines `only` names (path -> 0-based lines)."""
    paths = [p for p in sorted(SRC.rglob("*.py")) if only is None or p in only]
    return [
        c for path in paths for c in _file_candidates(path, None if only is None else only[path])
    ]


def run(cmd: list[str], timeout: int) -> str:
    """`"pass"`, `"fail"`, or `"timeout"`.

    A timeout is NOT a catch, and folding it into one would make every number
    here flatter than the truth: a suite that did not finish because the machine
    was busy would silently suppress a real survivor. It gets its own bucket so
    an inconclusive run looks inconclusive.
    """
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPYCACHEPREFIX", None)  # caches outside SRC would escape the purge
    # Its own process group: `uv run` has pytest as a child, and killing only
    # `uv` would leave that running against the next mutant (#1059).
    with subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    ) as proc:
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return "timeout"
        finally:
            # Also reached by Ctrl-C, which a separate group does not receive.
            _kill_group(proc)
    return "pass" if code == 0 else "fail"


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
    return subprocess.run(["git", "diff", "--quiet", "--", str(SRC)]).returncode == 0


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


def _verdict(path: Path) -> str:
    """The mutated module's own test file first, then the whole suite if that passes."""
    own = TESTS / f"test_{path.stem}.py"
    verdict = run([*FULL_SUITE, str(own)], 180) if own.exists() else "pass"
    if verdict == "pass":
        verdict = run(FULL_SUITE, FULL_SUITE_TIMEOUT)
    return verdict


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
    return parser.parse_args(argv)


def _reach(args: argparse.Namespace) -> dict[Path, set[int]] | None:
    """The lines to mutate, or None for the whole of `SRC`."""
    if args.since is None and args.files is None:
        return None
    named = {Path(f) for f in args.files or ()}
    if args.since is not None:
        changed = changed_lines(args.since)
        return {p: ls for p, ls in changed.items() if p in named} if named else changed
    reach: dict[Path, set[int]] = {}
    for path in named:
        if not path.is_file() or not path.is_relative_to(SRC):
            raise ValueError(f"{path} is not a file under {SRC}")
        reach[path] = set(range(len(path.read_text(encoding="utf-8").splitlines())))
    return reach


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
    print(f"# {len(picks)} mutations from {len(pool)} candidate lines in {scope}\n")

    survivors: list[tuple[Path, int, str, str]] = []
    inconclusive: list[tuple[Path, int, str]] = []
    for k, (path, i, pat, repl, label) in enumerate(picks, 1):
        original = path.read_text(encoding="utf-8")
        try:
            # The mutating write lives INSIDE the try, so an interrupt between
            # writing and testing still reaches the restore below. Outside it,
            # a Ctrl-C in that window left the tree corrupted.
            lines = original.splitlines(keepends=True)
            before = lines[i]
            lines[i] = re.sub(pat, repl, lines[i], count=1)
            _write_source(path, "".join(lines))

            verdict = _verdict(path)

            if verdict == "timeout":
                inconclusive.append((path, i + 1, label))
                print(f"TIMEOUT   {path}:{i + 1}  [{label}]  (not counted either way)")
            elif verdict == "pass":
                survivors.append((path, i + 1, label, lines[i].strip()[:88]))
                print(
                    f"SURVIVED  {path}:{i + 1}  [{label}]\n"
                    f"          - {before.strip()[:84]}\n          + {lines[i].strip()[:84]}"
                )
        finally:
            _write_source(path, original)
        if k % 10 == 0:
            print(f"# ... {k}/{len(picks)} done, {len(survivors)} survivors", flush=True)

    caught = len(picks) - len(survivors) - len(inconclusive)
    print(f"\n# {len(survivors)} survived, {caught} caught, {len(inconclusive)} inconclusive")
    if not _clean_tree():
        print(f"# WARNING: {SRC} is dirty after the run; a restore did not complete.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
