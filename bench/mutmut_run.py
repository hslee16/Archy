"""Mutation-test the modules a branch changed with mutmut, in a throwaway copy (#1388).

`bench/mutate.py` is the in-repo engine and stays the reference for what a survivor
means. This is the faster one: mutmut picks each mutant's tests from per-line coverage
instead of running the whole affected selection, so a small module takes minutes where
`mutate.py` takes hours, and it mutates kinds `bench/_mutants.py` has no operator for
(a swapped method, a dropped or `None` argument, `or True`, `continue` to `break`).
Measured on `headers.py` and `duplicates.py`: 382 and 520 mutants in 15 and 8 minutes
against 95 and 125 in 3h25m and 6h37m, with 26 real survivors in statements `mutate.py`
had not flagged.

    uv run python bench/mutmut_run.py --since origin/main
    uv run python bench/mutmut_run.py --files src/archy/headers.py

Nothing touches the working tree. The tracked and untracked files are copied to a
temporary directory with its own Python 3.12+ environment (mutmut needs it for the
coverage it records, and archy supports 3.10), mutmut's config is appended to the copy's
`pyproject.toml`, and the copy is removed afterwards unless `--keep`.

A survivor is a change no test noticed; it still needs a human to say whether it is a
gap or an equivalent mutant. `timeout`, `suspicious` and `segfault` are NOT MEASURED (a
`segfault` here is a real SIGSEGV in mutmut's forked worker, seen on macOS in about a quarter of
the mutants of `cycles.py`, `coupling.py` and `score_compare.py`, #1423), and
so is any mutant mutmut did not reach: they are named, and the run exits 1, never counted
as killed. A run whose own tests fail inside the copy stops at "failed to collect stats":
add the test to `bench/mutmut_deselect.txt` with the reason, never to a skip list here.

Not wired into CI, for the reason `mutate.py` is not: no kill-rate threshold has been
pre-registered, and one fitted to today's number would be a gate on nothing.

archy:owns        build_config, commit_copy, copy_tree, deselected, main, module_glob,
                  tally
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mutate import changed_lines

MUTMUT = "mutmut==3.10.0"
DESELECT = Path(__file__).with_name("mutmut_deselect.txt")
RUN_TIMEOUT = 6 * 3600
# What mutmut calls a mutant it could not judge or did not reach.
NOT_MEASURED = ("timeout", "suspicious", "segfault", "no tests", "not checked", "interrupted")


def _is_module(path: Path) -> bool:
    parts = path.with_suffix("").parts
    return path.suffix == ".py" and parts[:2] == ("src", "archy") and parts[-1] != "__init__"


def module_glob(path: str | Path) -> str:
    """The mutmut name glob for one file under `src/archy`; ValueError for any other."""
    parts = Path(path).with_suffix("").parts
    if not _is_module(Path(path)):
        raise ValueError(
            f"{path}: not a module under src/archy (a package __init__ is unsupported)"
        )
    return ".".join(parts[1:]) + ".*"


def deselected(path: Path = DESELECT) -> list[str]:
    """The node ids in `bench/mutmut_deselect.txt`, without comments or blank lines."""
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def build_config(top_level: list[str], skipped: list[str]) -> str:
    """The `[tool.mutmut]` table: the whole repo is copied, and `skipped` tests are not run."""
    return (
        "\n[tool.mutmut]\n"
        'source_paths = ["src/archy/"]\n'
        "debug = true\n"
        f"also_copy = {json.dumps(top_level)}\n"
        f"pytest_add_cli_args = {json.dumps([f'--deselect={node}' for node in skipped])}\n"
    )


def copy_tree(source: Path, dest: Path) -> list[str]:
    """Copy what git would list (tracked, plus untracked and not ignored) into `dest`.

    Returns the top-level names other than `src` and `tests`, which mutmut copies itself
    but needs told about the rest of the repository because tests read it.
    """
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=source,
        capture_output=True,
        check=True,
    ).stdout.decode()
    for name in filter(None, listing.split("\0")):
        if (source / name).is_file():
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, target, follow_symlinks=False)
    top = {name.split("/", 1)[0] for name in listing.split("\0") if name}
    return sorted(top - {"src", "tests"})


def commit_copy(dest: Path) -> None:
    """Make the copy a git repository with one commit, as the checkout it came from is.

    Some tests ask git for `HEAD`, and a plain directory has none; the copy then fails them
    for a reason that is about the copy and not the suite.
    """
    identity = ["-c", "user.email=m@m.m", "-c", "user.name=mutmut", "-c", "commit.gpgsign=false"]
    for cmd in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-q", "-m", "copy"]):
        subprocess.run(["git", "-C", str(dest), *cmd], capture_output=True, check=True)


def tally(results: str, globs: list[str]) -> dict[str, list[str]]:
    """`mutmut results --all true` as status -> mutant names, for the modules in `globs` only.

    mutmut generates mutants for the whole package and lists every one, so the rest show up
    as "not checked"; counting them as not measured would fail every run for no reason.
    """
    prefixes = tuple(glob.removesuffix("*") for glob in globs)
    found: dict[str, list[str]] = {}
    for line in results.splitlines():
        name, sep, status = line.strip().partition(": ")
        if sep and name.startswith(prefixes):
            found.setdefault(status.strip(), []).append(name)
    return found


def _run(cmd: list[str], cwd: Path, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False, timeout=timeout
    )


def _targets(args: argparse.Namespace) -> list[str]:
    if args.files:
        return [str(Path(f)) for f in args.files]
    return [str(path) for path in sorted(changed_lines(args.since))]


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mutation-test changed modules with mutmut.")
    reach = parser.add_mutually_exclusive_group(required=True)
    reach.add_argument("--since", metavar="REF", help="modules this branch changed since REF")
    reach.add_argument("--files", nargs="+", metavar="FILE", help="these files under src/archy")
    parser.add_argument("--python", default="3.13", help="interpreter for the copy (3.12+)")
    parser.add_argument("--keep", action="store_true", help="leave the copy for inspection")
    return parser.parse_args(argv)


def _mutmut(copy: Path) -> str:
    return str(copy / ".venv/bin/mutmut")


def _survivor(copy: Path, name: str) -> str:
    """One survivor and the lines before and after, as printed."""
    shown = _run([_mutmut(copy), "show", name], copy).stdout
    diff = [
        f"          {line}"
        for line in shown.splitlines()
        if line[:1] in "+-" and line[:3] not in {"---", "+++"}
    ]
    return "\n".join([f"SURVIVED  {name}", *diff])


def _report(copy: Path, found: dict[str, list[str]]) -> int:
    survived = found.get("survived", [])
    unmeasured = {st: ns for st, ns in found.items() if any(word in st for word in NOT_MEASURED)}
    missed = sum(len(ns) for ns in unmeasured.values())
    print(f"{len(found.get('killed', []))} killed, {len(survived)} survived, {missed} not measured")
    for name in survived:
        print(_survivor(copy, name))
    for status, names in unmeasured.items():
        print(f"NOT MEASURED ({status}): " + ", ".join(names))
    return 1 if unmeasured else 0


def _prepare(copy: Path, python: str) -> str | None:
    """Fill `copy` and build its environment; the reason it could not, or None."""
    top = copy_tree(Path.cwd(), copy)
    commit_copy(copy)
    with (copy / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write(build_config(top, deselected()))
    interpreter = str(copy / ".venv/bin/python")
    install = ["uv", "pip", "install", "--python", interpreter, "-e", ".[contracts]"]
    for cmd in (
        ["uv", "venv", "--python", python, str(copy / ".venv")],
        [*install, "--group", "dev", MUTMUT],
    ):
        done = _run(cmd, copy)
        if done.returncode:
            return " ".join(done.stderr.strip().splitlines()[-1:]) or "setup failed"
    return None


def _mutate(copy: Path, globs: list[str]) -> str | None:
    """Run mutmut over `globs`; the reason it stopped, or None."""
    ran = _run([_mutmut(copy), "run", *globs], copy, RUN_TIMEOUT)
    if not ran.returncode:
        return None
    failed = [ln for ln in (ran.stdout + ran.stderr).splitlines() if ln.startswith("FAILED")]
    return "\n".join(
        [
            *(failed or ["mutmut stopped"]),
            "A test fails inside the copy: see bench/mutmut_deselect.txt.",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    args = _arguments(sys.argv[1:] if argv is None else argv)
    try:
        globs = [module_glob(path) for path in _targets(args)]
    except ValueError as exc:
        print(f"mutmut_run: {exc}", file=sys.stderr)
        return 1
    if not globs:
        print("mutmut_run: nothing under src/archy changed, so nothing was measured.")
        return 1
    copy = Path(tempfile.mkdtemp(prefix="archy-mutmut-"))
    try:
        stopped = _prepare(copy, args.python) or _mutate(copy, globs)
        if stopped:
            print(stopped, file=sys.stderr)
            return 1
        results = _run([_mutmut(copy), "results", "--all", "true"], copy).stdout
        return _report(copy, tally(results, globs))
    finally:
        if args.keep:
            print(f"copy kept at {copy}", file=sys.stderr)
        else:
            shutil.rmtree(copy, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
