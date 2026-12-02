#!/usr/bin/env python
"""Old versus new output of the same commands, to check a refactor changed nothing (#895).

Each scenario is a command line over a named corpus. It runs against a clean checkout
of a base ref (a `git worktree`, so the working tree is untouched) and against the
working tree, with `PYTHONHASHSEED` pinned, and the stdout, stderr and exit code of
both sides are compared byte for byte.

A match proves the compared outputs are identical on the compared inputs, and nothing
more. So the report says what was exercised, and the harness refuses to answer when
nothing was:

- A capture is an error when its exit code is 2 or more (archy's refusals and click's
  usage errors) or its stdout is empty. A scenario is exercised when the BASE side is
  not an error, because two sides that both print the same usage text match vacuously.
- If no scenario is exercised the run is refused (exit 2) and lists each one.
- Both sides must import the module from the tree they were given, so a stale
  editable install cannot make the two sides the same code.

Only what differs by construction is normalised: the two checkout paths become `<SRC>`
and the corpus path becomes `<CORPUS>`. The report counts each replacement so a
normaliser that rewrote a real difference away is visible.

Scenarios live in a JSON list (`bench/equivalence_scenarios.json` is archy's own):
`{"name": ..., "corpus": <path from the repo root>, "args": [...]}`, where `{corpus}`
inside an argument is replaced by the corpus path. Both sides read the corpus from the
base checkout, so it must be tracked at the base ref. Add the scenarios that reach the
branches the refactor touched: clean, violating, partial, empty, unparsable, a name
that matches nothing.

Usage:
    uv run python bench/equivalence.py --base origin/main
    uv run python bench/equivalence.py --base HEAD~1 --scenarios my_scenarios.json --json

Exit 0 when every scenario matches, 1 when one differs, 2 when the comparison is
refused.

archy:owns        Capture, EmptyComparison, Outcome, Scenario, compare, is_error, main,
                  normalise, render_report, run_cli
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import subprocess
import sys
from pathlib import Path

from _common import REPO_ROOT, worktree_at
from pydantic import BaseModel, ConfigDict

SRC_TOKEN = "<SRC>"
CORPUS_TOKEN = "<CORPUS>"
DEFAULT_SCENARIOS = Path(__file__).resolve().parent / "equivalence_scenarios.json"


class EmptyComparison(ValueError):
    """No scenario was exercised, so a match would prove nothing."""


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    corpus: str
    args: tuple[str, ...]


class Capture(BaseModel):
    model_config = ConfigDict(frozen=True)

    stdout: str
    stderr: str
    code: int
    replaced: int = 0


class Outcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    base: Capture
    new: Capture

    @property
    def equal(self) -> bool:
        return (self.base.stdout, self.base.stderr, self.base.code) == (
            self.new.stdout,
            self.new.stderr,
            self.new.code,
        )

    @property
    def exercised(self) -> bool:
        return not is_error(self.base)


def is_error(capture: Capture) -> bool:
    """An error message or usage text, not a result: exit 2 or more, or nothing on stdout."""
    return capture.code >= 2 or not capture.stdout.strip()


def normalise(text: str, replacements: dict[str, str]) -> tuple[str, int]:
    """`text` with each path replaced by its token, and how many replacements were made.

    Longer paths go first so a path that contains another is not half-replaced.
    """
    count = 0
    for path in sorted(replacements, key=len, reverse=True):
        count += text.count(path)
        text = text.replace(path, replacements[path])
    return text, count


def _path_forms(path: Path) -> list[str]:
    return list({str(path), str(path.resolve())})


def _imported_from(src: Path, module: str) -> bool:
    """True when `module` imports from under `src` with the environment `run_cli` uses."""
    probe = subprocess.run(
        [sys.executable, "-c", f"import {module}; print({module}.__file__)"],
        capture_output=True,
        text=True,
        env=_env(src),
        check=False,
    )
    where = Path(probe.stdout.strip()).resolve() if probe.returncode == 0 else None
    return where is not None and where.is_relative_to((src / "src").resolve())


def _env(src: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(src / "src"), env.get("PYTHONPATH")]))
    return env


def run_cli(src: Path, scenario: Scenario, module: str, replacements: dict[str, str]) -> Capture:
    """`python -m module ARGS` from the tree at `src`, output normalised by `replacements`.

    `{corpus}` in an argument is the path whose replacement is `CORPUS_TOKEN`.
    """
    corpus = next(p for p, token in replacements.items() if token == CORPUS_TOKEN)
    args = [a.replace("{corpus}", corpus) for a in scenario.args]
    proc = subprocess.run(
        [sys.executable, "-m", module, *args],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        env=_env(src),
        check=False,
    )
    out, n_out = normalise(proc.stdout, replacements)
    err, n_err = normalise(proc.stderr, replacements)
    return Capture(stdout=out, stderr=err, code=proc.returncode, replaced=n_out + n_err)


def _outcome(scenario: Scenario, old: Path, new: Path, module: str) -> Outcome:
    """Both sides on the corpus as the base checkout has it, both checkouts named `<SRC>`.

    Both checkout paths are normalised on both sides: a tool that prints a path it
    found by walking up (a config file) names the base checkout even when it is the
    new side that printed it.
    """
    corpus = old / scenario.corpus
    replacements = {p: SRC_TOKEN for tree in (old, new) for p in _path_forms(tree)}
    replacements.update({p: CORPUS_TOKEN for p in _path_forms(corpus)})
    return Outcome(
        name=scenario.name,
        base=run_cli(old, scenario, module, replacements),
        new=run_cli(new, scenario, module, replacements),
    )


def _require_own_tree(module: str, *sides: Path) -> None:
    for side in sides:
        if not _imported_from(side, module):
            raise RuntimeError(f"`import {module}` does not resolve under {side / 'src'}")


def _require_exercised(outcomes: list[Outcome]) -> None:
    if not any(o.exercised for o in outcomes):
        names = ", ".join(o.name for o in outcomes) or "(none given)"
        raise EmptyComparison(
            f"no scenario ran to a result on the base side, so a match would prove nothing: {names}"
        )


def compare(
    root: Path, base: str, scenarios: list[Scenario], module: str = "archy"
) -> list[Outcome]:
    """Run every scenario on `base` and on the working tree at `root`.

    The corpus is read from the base checkout for BOTH sides, so they analyse the same
    bytes and only the tool differs (a corpus the refactor edits would otherwise
    differ by construction). It must therefore be tracked at `base`.

    Raises ValueError when `base` is not a commit, EmptyComparison when no scenario
    ran to a non-error result on the base side, and RuntimeError when either side
    does not import `module` from its own tree.
    """
    with worktree_at(root, base, prefix="archy-equivalence-") as old:
        _require_own_tree(module, old, root)
        outcomes = [_outcome(s, old, root, module) for s in scenarios]
    _require_exercised(outcomes)
    return outcomes


def _diff(outcome: Outcome) -> list[str]:
    lines: list[str] = []
    for label in ("stdout", "stderr"):
        before, after = getattr(outcome.base, label), getattr(outcome.new, label)
        if before != after:
            lines.extend(
                difflib.unified_diff(
                    before.splitlines(),
                    after.splitlines(),
                    f"base {label}",
                    f"new {label}",
                    lineterm="",
                )
            )
    if outcome.base.code != outcome.new.code:
        lines.append(f"exit code: base {outcome.base.code}, new {outcome.new.code}")
    return lines


def render_report(outcomes: list[Outcome], limit: int = 40) -> str:
    """One line per scenario, the diff of each that differs, and what was not exercised."""
    lines = []
    for o in outcomes:
        verdict = "same" if o.equal else "DIFFERENT"
        note = "" if o.exercised else "  (base side is an error: not exercised)"
        lines.append(
            f"{verdict:9} {o.name}: {len(o.base.stdout)} bytes, exit {o.base.code}{note}"
            f"  [normalised {o.base.replaced + o.new.replaced} path(s)]"
        )
        lines.extend(f"    {ln}" for ln in _diff(o)[:limit])
    skipped = [o.name for o in outcomes if not o.exercised]
    done = len(outcomes) - len(skipped)
    lines.append("")
    lines.append(f"# {done} of {len(outcomes)} scenarios exercised the commands")
    if skipped:
        lines.append(f"# not exercised (errors on the base side): {', '.join(skipped)}")
    lines.append(
        "# A match proves these outputs are identical on these inputs, nothing about "
        "branches no scenario reaches."
    )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="origin/main", help="git ref of the old side")
    ap.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    ap.add_argument("--module", default="archy", help="the package the commands run")
    ap.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    ns = _parser().parse_args(argv)
    try:
        scenarios = [Scenario(**row) for row in json.loads(ns.scenarios.read_text())]
        outcomes = compare(root, ns.base, scenarios, ns.module)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"# refusing to compare: {exc}", file=sys.stderr)
        return 2
    if ns.json:
        print(
            json.dumps(
                [{**o.model_dump(), "equal": o.equal, "exercised": o.exercised} for o in outcomes],
                indent=2,
            )
        )
    else:
        print(render_report(outcomes))
    return 0 if all(o.equal for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
