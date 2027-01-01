#!/usr/bin/env python
"""Old versus new output of the same commands, to check a refactor changed nothing (#895).

Each scenario is a command line, or a Python function call, over a named corpus. It
runs against a clean checkout of a base ref (a `git worktree`, so the working tree is
untouched) and against the working tree, with `PYTHONHASHSEED` pinned, and the stdout,
stderr and exit code of both sides are compared byte for byte. A call's stdout is its
payload's `model_dump_json` (see `_equivalence_call.py`), which writes NaN, infinity
and None all as `null`, so a change between those three is not seen.

A match proves the compared outputs are identical on the compared inputs, and nothing
more. So the report says what was exercised, and the harness refuses to answer when
nothing was:

- A capture is an error when its exit code is 2 or more (archy's refusals and click's
  usage errors) or negative (killed), or its stdout is empty. A call exits 2 when it
  raises or its payload refuses (`error` set, `nothing_resolved`). A scenario is
  exercised when the BASE side is not an error, because two sides that both print the
  same usage text match vacuously.
- If no scenario is exercised the run is refused (exit 2) and lists each one.
- Both sides must import the module from the tree they were given, so a stale
  editable install cannot make the two sides the same code.

Only what differs by construction is normalised: the two tool checkout paths become
`<SRC>`, the separate corpus checkout becomes `<CHECKOUT>`, and the corpus path becomes
`<CORPUS>`. The report counts each replacement so a
normaliser that rewrote a real difference away is visible.

Scenarios live in a JSON list (`bench/equivalence_scenarios.json` is archy's own):
`{"name": ..., "corpus": <path from the repo root>, "args": [...]}` for a command, or
`"call": "archy.mcp_runs:run_check", "kwargs": {...}` in place of `args`. `{corpus}`
inside an argument or a keyword value is replaced by the corpus path. `setup` (a list
of command argument lists, run by the same side first) and `append` (`{file under the
corpus: text}`, applied after `setup`) build state such as a baseline and then an edit.
Both sides read the corpus from a separate checkout of the base commit, so it must
be tracked at the base ref and resolve inside that checkout, and every command and
call must name it with `{corpus}`.
That checkout is reset before each side runs, so one side never reads a cache
or baseline the other wrote. Add the scenarios that reach the branches the refactor
touched: clean, violating, partial, empty, unparsable, a name that matches nothing.

`--canary` checks the harness instead of the refactor: it compares the new side with a
copy of itself, which must match, then makes one deliberate behaviour change to the
copy (`CANARY`) and fails unless every kind of scenario in the list reports it.

`--new REF` compares two refs instead of a ref and the working tree, to re-check a
past refactor. `bench/equivalence_876_scenarios.json` is the #876 `cli_render` split,
which predates `archy/__main__.py`:
`--base 60a9fed2 --new bc357869 --module archy.cli --scenarios` that file.

Usage:
    uv run python bench/equivalence.py --base origin/main
    uv run python bench/equivalence.py --base HEAD~1 --scenarios my_scenarios.json --json
    uv run python bench/equivalence.py --canary

Exit 0 when every scenario matches, 1 when one differs, 2 when the comparison is
refused. With `--canary`: 0 when the change is reported, 1 when it is not, 2 when
refused.

archy:owns        Canary, Capture, EmptyComparison, Outcome, Scenario, Target,
                  canary_run, compare, is_error, main, missed_kinds, normalise,
                  render_report, run_scenario
archy:mirrored-by Outcome also in bench.simulate_moves,
                  Target also in bench.importers_lister
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from _common import REPO_ROOT, git_env, worktree_at
from pydantic import BaseModel, ConfigDict, model_validator

SRC_TOKEN = "<SRC>"
CHECKOUT_TOKEN = "<CHECKOUT>"
CORPUS_TOKEN = "<CORPUS>"
CORPUS_ARG = "{corpus}"
DEFAULT_SCENARIOS = Path(__file__).resolve().parent / "equivalence_scenarios.json"
CALL_DRIVER = Path(__file__).resolve().parent / "_equivalence_call.py"
Kind = Literal["cli", "call"]


class EmptyComparison(ValueError):
    """No scenario was exercised, so a match would prove nothing."""


class Canary(BaseModel):
    """One deliberate behaviour change: `find`, once in `file`, becomes `replace`."""

    model_config = ConfigDict(frozen=True)

    file: str
    find: str
    replace: str


# Every import edge reports the line after its own. It sits under the graph build, so
# `check`, `cycles` and the graph dumps all show it, from the CLI and the MCP payloads.
CANARY = Canary(
    file="src/archy/graph_assemble.py",
    find="lines=(ref.line,),",
    replace="lines=(ref.line + 1,),",
)


class Target(BaseModel):
    """What is compared: `base` against `new`, a ref or the working tree at `root`."""

    model_config = ConfigDict(frozen=True)

    root: Path
    base: str
    new: str | None = None
    module: str = "archy"


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    corpus: str
    args: tuple[str, ...] = ()
    call: str | None = None
    kwargs: dict[str, object] = {}
    setup: tuple[tuple[str, ...], ...] = ()
    append: dict[str, str] = {}

    @model_validator(mode="after")
    def _one_kind(self) -> Scenario:
        if bool(self.args) == bool(self.call):
            raise ValueError(f"scenario {self.name!r} needs exactly one of `args` and `call`")
        if self.kwargs and not self.call:
            raise ValueError(f"scenario {self.name!r} has `kwargs` but no `call`")
        return self

    @model_validator(mode="after")
    def _names_the_corpus(self) -> Scenario:
        """A command with no path runs on the current directory, the user's own tree."""
        commands = [*([self.args] if self.args else []), *self.setup]
        texts = [" ".join(c) for c in commands]
        if self.call:
            texts.append(json.dumps(self.kwargs))
        if not all(CORPUS_ARG in t for t in texts):
            raise ValueError(
                f"scenario {self.name!r} needs {CORPUS_ARG} in `args` or `kwargs` "
                "and in every `setup` command"
            )
        return self

    @property
    def kind(self) -> Kind:
        return "call" if self.call else "cli"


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
    kind: Kind = "cli"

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
    """Not a result: exit 2 or more, killed by a signal, or nothing on stdout."""
    return capture.code >= 2 or capture.code < 0 or not capture.stdout.strip()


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
    env = git_env()
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(src / "src"), env.get("PYTHONPATH")]))
    return env


def _python_args(scenario: Scenario, module: str, corpus: str) -> list[str]:
    if scenario.call is None:
        return ["-m", module, *(a.replace(CORPUS_ARG, corpus) for a in scenario.args)]
    kwargs = json.dumps(scenario.kwargs).replace(CORPUS_ARG, json.dumps(corpus)[1:-1])
    return ["-c", CALL_DRIVER.read_text(), scenario.call, kwargs]


def _run(src: Path, args: list[str], replacements: dict[str, str]) -> Capture:
    proc = subprocess.run(
        [sys.executable, *args],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        env=_env(src),
        check=False,
    )
    out, n_out = normalise(proc.stdout, replacements)
    err, n_err = normalise(proc.stderr, replacements)
    return Capture(stdout=out, stderr=err, code=proc.returncode, replaced=n_out + n_err)


def _append(corpus: Path, edits: dict[str, str]) -> None:
    """Append to files under `corpus`; never to one outside it, never creating one."""
    for name, text in edits.items():
        target = (corpus / name).resolve()
        if not (target.is_relative_to(corpus.resolve()) and target.is_file()):
            raise ValueError(f"`append` target {name!r} is not a file under the corpus")
        with target.open("a") as handle:
            handle.write(text)


def run_scenario(
    src: Path, scenario: Scenario, module: str, replacements: dict[str, str]
) -> Capture:
    """The scenario run by the tree at `src`, output normalised by `replacements`.

    The corpus is the path whose replacement is `CORPUS_TOKEN`. A `setup` command that
    errors is the capture, with exit 2 or more, so the scenario is not exercised.
    """
    corpus = next(p for p, token in replacements.items() if token == CORPUS_TOKEN)
    for args in scenario.setup:
        step = Scenario(name=scenario.name, corpus=scenario.corpus, args=args)
        done = _run(src, _python_args(step, module, corpus), replacements)
        if done.code >= 2 or done.code < 0:
            return done.model_copy(update={"code": max(done.code, 2)})
    _append(Path(corpus), scenario.append)
    return _run(src, _python_args(scenario, module, corpus), replacements)


def _reset(checkout: Path) -> None:
    """Back to the committed files: no cache, baseline or edit left by an earlier run.

    Only ever called on the harness's own temporary checkout. `GIT_*` is dropped so an
    inherited `GIT_DIR` cannot point the clean at someone's real tree.
    """
    env = git_env()
    for args in (["checkout", "--quiet", "--", "."], ["clean", "-fdxq", "-e", "__pycache__"]):
        done = subprocess.run(
            ["git", "-C", str(checkout), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if done.returncode != 0:
            raise RuntimeError(f"cannot reset {checkout}: {done.stderr.strip()}")


def _corpus_in(checkout: Path, scenario: Scenario) -> Path:
    """The corpus under the temporary checkout; outside it, edits and caches would stay."""
    corpus = checkout / scenario.corpus
    if not corpus.resolve().is_relative_to(checkout.resolve()):
        raise ValueError(
            f"scenario {scenario.name!r}: corpus {scenario.corpus!r} is not inside the checkout"
        )
    return corpus


def _outcome(scenario: Scenario, checkout: Path, sides: tuple[Path, Path], module: str) -> Outcome:
    """Both `sides` analyse the corpus as the separate `checkout` has it.

    Keep paths into the corpus checkout distinct from paths into either tool
    checkout, even for config files found outside the selected corpus.
    """
    corpus = _corpus_in(checkout, scenario)
    replacements = {p: SRC_TOKEN for tree in sides for p in _path_forms(tree)}
    replacements.update({p: CHECKOUT_TOKEN for p in _path_forms(checkout)})
    replacements.update({p: CORPUS_TOKEN for p in _path_forms(corpus)})
    captures = []
    for side in sides:
        _reset(checkout)
        captures.append(run_scenario(side, scenario, module, replacements))
    return Outcome(name=scenario.name, kind=scenario.kind, base=captures[0], new=captures[1])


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


def _require_calls_into(module: str, scenarios: list[Scenario]) -> None:
    """A call outside `module` would run the same code on both sides."""
    for s in scenarios:
        if s.call is not None and s.call.partition(":")[0].split(".")[0] != module:
            raise ValueError(f"scenario {s.name!r} calls {s.call!r}, which is not in {module!r}")


@contextmanager
def _new_side(target: Target) -> Iterator[Path]:
    """The working tree, or a checkout of `target.new` when one is given."""
    if target.new is None:
        yield target.root
        return
    with worktree_at(target.root, target.new, prefix="archy-equivalence-new-") as tree:
        yield tree


def compare(target: Target, scenarios: list[Scenario]) -> list[Outcome]:
    """Run every scenario on the base ref and on the new side of `target`.

    Both sides analyse the same corpus from a separate checkout of the base
    commit. This keeps the input bytes fixed and lets source and corpus paths
    retain distinct tokens, even when the corpus is "." or "src".

    Raises ValueError when a ref cannot be checked out or a scenario is invalid,
    EmptyComparison when no scenario ran to a non-error result on the base side, and
    RuntimeError when either side does not import the module from its own tree.
    """
    _require_calls_into(target.module, scenarios)
    with (
        worktree_at(target.root, target.base, prefix="archy-equivalence-") as checkout,
        worktree_at(checkout, "HEAD", prefix="archy-equivalence-base-") as old,
        _new_side(target) as tree,
    ):
        _require_own_tree(target.module, old, tree)
        outcomes = [_outcome(s, checkout, (old, tree), target.module) for s in scenarios]
    _require_exercised(outcomes)
    return outcomes


def _apply(canary: Canary, tree: Path) -> None:
    target = tree / canary.file
    text = target.read_text() if target.is_file() else ""
    if text.count(canary.find) != 1 or canary.find == canary.replace:
        raise RuntimeError(
            f"the canary does not apply: {canary.find!r} must occur exactly once in "
            f"{canary.file} and be replaced by something else"
        )
    target.write_text(text.replace(canary.find, canary.replace))
    # a same-length edit within the same second would otherwise run the stale bytecode
    shutil.rmtree(target.parent / "__pycache__", ignore_errors=True)


def canary_run(target: Target, scenarios: list[Scenario], canary: Canary = CANARY) -> list[Outcome]:
    """The new side against a copy of itself with `canary` applied.

    The unchanged copy is compared first and must match, so a difference afterwards is
    the canary's and not nondeterminism or the base-to-new change under review. The
    corpus still comes from the base ref. Raises as `compare` does, and RuntimeError
    when the unchanged copy differs or the canary does not apply.
    """
    _require_calls_into(target.module, scenarios)
    with (
        worktree_at(target.root, target.base, prefix="archy-equivalence-") as checkout,
        _new_side(target) as tree,
        tempfile.TemporaryDirectory(prefix="archy-equivalence-canary-") as scratch,
    ):
        twin = Path(scratch) / "tree"
        shutil.copytree(tree / "src", twin / "src", ignore=shutil.ignore_patterns("__pycache__"))
        _require_own_tree(target.module, tree, twin)
        sides = (tree, twin)
        control = [_outcome(s, checkout, sides, target.module) for s in scenarios]
        _require_exercised(control)
        unstable = [o.name for o in control if not o.equal]
        if unstable:
            raise RuntimeError(
                f"an unchanged copy already differs, so the canary proves nothing: {unstable}"
            )
        _apply(canary, twin)
        return [_outcome(s, checkout, sides, target.module) for s in scenarios]


def missed_kinds(outcomes: list[Outcome]) -> list[Kind]:
    """Kinds of scenario present in which no exercised one reported a difference."""
    seen = {o.kind for o in outcomes if o.exercised and not o.equal}
    return sorted({o.kind for o in outcomes} - seen)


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
    ap.add_argument("--new", help="git ref of the new side (default: the working tree)")
    ap.add_argument("--canary", action="store_true", help="check that a change is reported")
    return ap


def _same_commit(root: Path, first: str, second: str) -> bool:
    shas = [
        subprocess.run(
            ["git", "-C", str(root), "rev-parse", f"{ref}^{{commit}}"],
            capture_output=True,
            text=True,
            env=git_env(),
            check=False,
        ).stdout
        for ref in (first, second)
    ]
    return shas[0] == shas[1]


def _note_same_commit(root: Path, base: str, new: str | None) -> None:
    if new is not None and _same_commit(root, base, new):
        print(
            "# --base and --new are the same commit: a match says nothing about a change",
            file=sys.stderr,
        )


def _print(outcomes: list[Outcome], as_json: bool) -> None:
    if as_json:
        rows = [{**o.model_dump(), "equal": o.equal, "exercised": o.exercised} for o in outcomes]
        print(json.dumps(rows, indent=2))
    else:
        print(render_report(outcomes))


def _canary_verdict(outcomes: list[Outcome]) -> int:
    """Printed to stderr, so `--json` stdout stays one document."""
    missed = missed_kinds(outcomes)
    if missed:
        print(f"# canary NOT reported by any {', '.join(missed)} scenario", file=sys.stderr)
        return 1
    print("# canary reported: the harness sees a behaviour change", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None, root: Path = REPO_ROOT, canary: Canary = CANARY) -> int:
    ns = _parser().parse_args(argv)
    try:
        scenarios = [Scenario.model_validate(row) for row in json.loads(ns.scenarios.read_text())]
        target = Target(root=root, base=ns.base, new=ns.new, module=ns.module)
        if ns.canary:
            outcomes = canary_run(target, scenarios, canary)
        else:
            outcomes = compare(target, scenarios)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"# refusing to compare: {exc}", file=sys.stderr)
        return 2
    _print(outcomes, ns.json)
    if ns.canary:
        return _canary_verdict(outcomes)
    _note_same_commit(root, ns.base, ns.new)
    return 0 if all(o.equal for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
