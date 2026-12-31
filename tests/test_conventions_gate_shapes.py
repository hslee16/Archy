"""The gates census reads the ordinary spellings of an exit, not only a bare call (#1862).

Every fixture carries `control`, a plain `sys.exit(9)`, and every assertion lists it:
a fixture that stopped reaching the census would lose that row too.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.conventions import compute_conventions
from tests.conventions_helpers import _project

HEAD = "import os\nimport sys\ndef control():\n    sys.exit(9)\n"
CONTROL = ("control", "sys.exit", 9, "hardcoded")

Row = tuple[str, str, int | None, str]


def _gates(tmp_path: Path, body: str) -> list[Row]:
    """(function, kind, code, control) of every gate, `control` left out of the result
    once it is seen to be there."""
    report = compute_conventions(_project(tmp_path, {"cli.py": HEAD + body}))
    rows = [(g.function, g.kind, g.code, g.control) for g in report.gates]
    assert CONTROL in rows
    assert not report.errors
    return [row for row in rows if row != CONTROL]


EXPRESSIONS = {
    "returned": ("def f(bad):\n    if bad:\n        return sys.exit(4)\n", 4, "param:bad"),
    "returned context exit": (
        "def f(ctx, bad):\n    if bad:\n        return ctx.exit(4)\n",
        4,
        "param:bad",
    ),
    "short circuit": ("def f(ok):\n    ok or sys.exit(4)\n", 4, "param:ok"),
    "returned short circuit": ("def f(ok):\n    return ok or sys.exit(4)\n", 4, "param:ok"),
    # Every operand before the call decides whether it runs, not only the first.
    "later operand": (
        "def f(strict):\n    found = [1]\n    found and strict and sys.exit(4)\n",
        4,
        "param:strict",
    ),
    # Nothing comes before the call, so nothing decides it.
    "first operand": ("def f(ok):\n    sys.exit(4) or ok\n", 4, "hardcoded"),
    # An operand after the call does not decide it either.
    "operand after": ("def f(ok):\n    x = 1\n    x and sys.exit(4) and ok\n", 4, "hardcoded"),
    "chosen": ("def f(bad):\n    sys.exit(4) if bad else None\n", 4, "param:bad"),
    "chosen otherwise": ("def f(ok):\n    return 0 if ok else sys.exit(4)\n", 4, "param:ok"),
    # The statement's own condition and the `if` round it are both read.
    "short circuit under an if": (
        "def f(strict):\n    found = [1]\n    if strict:\n        found or sys.exit(4)\n",
        4,
        "param:strict",
    ),
    "own condition first": (
        "def f(strict, quiet):\n    if strict:\n        quiet or sys.exit(4)\n",
        4,
        "param:quiet",
    ),
}


@pytest.mark.parametrize(("body", "code", "control"), EXPRESSIONS.values(), ids=EXPRESSIONS.keys())
def test_an_exit_inside_a_statements_expression_is_a_gate(
    tmp_path: Path, body: str, code: int, control: str
):
    kind = "ctx.exit" if "ctx.exit" in body else "sys.exit"

    assert _gates(tmp_path, body) == [("f", kind, code, control)]


def test_both_branches_of_a_conditional_expression_are_read(tmp_path: Path):
    body = "def f(bad):\n    sys.exit(2) if bad else sys.exit(3)\n"

    assert _gates(tmp_path, body) == [
        ("f", "sys.exit", 2, "param:bad"),
        ("f", "sys.exit", 3, "param:bad"),
    ]


def test_quit_is_an_exit_and_a_bare_quit_is_success(tmp_path: Path):
    body = "def f(bad):\n    if bad:\n        quit(3)\ndef clean():\n    quit()\n"

    assert _gates(tmp_path, body) == [("f", "quit", 3, "param:bad")]


def test_the_builtins_take_the_status_by_keyword(tmp_path: Path):
    """`quit(code=0)` is a clean exit, where it was listed with an unknown code."""
    body = "def f():\n    quit(code=2)\n    exit(code=3)\ndef clean():\n    quit(code=0)\n"

    assert _gates(tmp_path, body) == [("f", "exit", 3, "hardcoded"), ("f", "quit", 2, "hardcoded")]


def test_sys_exit_takes_no_keyword(tmp_path: Path):
    """`sys.exit(code=0)` is a TypeError at run time, so it is not read as clean."""
    body = (
        "def f():\n    sys.exit(code=0)\n"
        "def g():\n    os._exit(code=0)\n"
        "def h():\n    raise SystemExit(code=0)\n"
    )

    assert _gates(tmp_path, body) == [
        ("f", "sys.exit", None, "hardcoded"),
        ("g", "os._exit", None, "hardcoded"),
        ("h", "SystemExit", None, "hardcoded"),
    ]


def test_os_abort_is_a_gate_with_no_code(tmp_path: Path):
    """`os.abort()` takes no status and never ends clean. A method that happens to be
    called `abort` is something else."""
    body = (
        "def f(bad):\n    if bad:\n        os.abort()\n"
        "def always():\n    os.abort()\n"
        "def other(job):\n    job.abort()\n    abort()\n"
    )

    assert _gates(tmp_path, body) == [
        ("always", "os.abort", None, "hardcoded"),
        ("f", "os.abort", None, "param:bad"),
    ]


def test_an_error_method_is_not_read_as_an_exit(tmp_path: Path):
    """argparse's `parser.error(...)` exits 2 and is left out on purpose: it is spelled
    like `logger.error(...)`, which does not exit."""
    body = (
        "def f(parser, logger, bad):\n"
        "    if bad:\n"
        "        logger.error('bad')\n"
        "        parser.error('bad')\n"
    )

    assert _gates(tmp_path, body) == []


GUARDS = {
    "return": ("    if not strict:\n        return\n    sys.exit(4)\n", "param:strict"),
    "return after other work": (
        "    if not strict:\n        print('ok')\n        return 0\n    sys.exit(4)\n",
        "param:strict",
    ),
    # The guard reaches into the blocks after it that state no test of their own.
    "into a later block": (
        "    if not strict:\n        return\n    with open('x'):\n        sys.exit(4)\n",
        "param:strict",
    ),
    # A guard on something local still leaves the `if` round it in charge.
    "under an if": (
        "    found = [1]\n"
        "    if strict:\n"
        "        if not found:\n"
        "            return\n"
        "        sys.exit(4)\n",
        "param:strict",
    ),
    "with an else": (
        "    if not strict:\n        return\n    else:\n        print('x')\n    sys.exit(4)\n",
        "param:strict",
    ),
    # Two guards are both conditions of what follows.
    "after an earlier guard": (
        "    found = [1]\n"
        "    if not strict:\n        return\n"
        "    if not found:\n        return\n"
        "    sys.exit(4)\n",
        "param:strict",
    ),
}


@pytest.mark.parametrize(("body", "control"), GUARDS.values(), ids=GUARDS.keys())
def test_a_guard_clause_is_a_condition_of_what_follows_it(tmp_path: Path, body: str, control: str):
    assert _gates(tmp_path, "def f(strict):\n" + body) == [("f", "sys.exit", 4, control)]


NOT_GUARDS = {
    # The exit comes first; the guard decides nothing about it.
    "a guard below the exit": "    sys.exit(4)\n    if not strict:\n        return\n",
    # Leaving a loop's body does not skip what follows the loop.
    "a guard in an earlier block": (
        "    for item in [1]:\n        if not strict:\n            return\n    sys.exit(4)\n"
    ),
    # An `if` on something local starts over, as on `main`: #2180.
    "a guard above an if that names no lever": (
        "    if not strict:\n        return\n    if print():\n        sys.exit(4)\n"
    ),
    "a guard above an else that names no lever": (
        "    if not strict:\n        return\n"
        "    if print():\n        pass\n    else:\n        sys.exit(4)\n"
    ),
    # Turning this test on swaps one failure for another: no lever on the exit.
    "a body that raises": "    if not strict:\n        raise ValueError('x')\n    sys.exit(4)\n",
    # These pick which items a loop works on, not whether the function fails.
    "a body that continues": (
        "    for item in [1]:\n        if not strict:\n            continue\n        sys.exit(4)\n"
    ),
    "a body that breaks": (
        "    while True:\n        if not strict:\n            break\n        sys.exit(4)\n"
    ),
    "a body that falls through": "    if not strict:\n        print('x')\n    sys.exit(4)\n",
    "a return that is not last": (
        "    if not strict:\n"
        "        if True:\n            return\n"
        "        print('x')\n"
        "    sys.exit(4)\n"
    ),
}


@pytest.mark.parametrize("body", NOT_GUARDS.values(), ids=NOT_GUARDS.keys())
def test_an_if_that_does_not_guard_the_exit_names_no_lever(tmp_path: Path, body: str):
    assert _gates(tmp_path, "def f(strict):\n" + body) == [("f", "sys.exit", 4, "hardcoded")]


EXITING_GUARDS = {"a bare exit": "sys.exit(2)", "a returned exit": "return sys.exit(2)"}


@pytest.mark.parametrize("leaves", EXITING_GUARDS.values(), ids=EXITING_GUARDS.keys())
def test_a_guard_that_exits_is_a_gate_of_its_own_and_no_lever_on_the_next(
    tmp_path: Path, leaves: str
):
    body = f"def f(strict):\n    if not strict:\n        {leaves}\n    sys.exit(4)\n"

    assert _gates(tmp_path, body) == [
        ("f", "sys.exit", 4, "hardcoded"),
        ("f", "sys.exit", 2, "param:strict"),
    ]


NEAREST = {
    "the later guard": (
        "def f(strict, quiet):\n"
        "    if quiet:\n        return\n"
        "    if not strict:\n        return\n"
        "    sys.exit(4)\n",
        "param:strict",
    ),
    "the later guard, the other way round": (
        "def f(strict, quiet):\n"
        "    if not strict:\n        return\n"
        "    if quiet:\n        return\n"
        "    sys.exit(4)\n",
        "param:quiet",
    ),
    # Not the attribute that sorts first, as inside one test: the nearer guard.
    "the later guard, by attribute": (
        "def f(args, cfg):\n"
        "    if args.quiet:\n        return\n"
        "    if not cfg.strict:\n        return\n"
        "    sys.exit(4)\n",
        "config:cfg.strict",
    ),
    "the short circuit before the guard": (
        "def f(strict, quiet):\n    if not strict:\n        return\n    quiet or sys.exit(4)\n",
        "param:quiet",
    ),
    # A nearer guard that names no lever leaves the one above it standing.
    "past a guard on something local": (
        "def f(strict):\n"
        "    data = [1]\n"
        "    if not strict:\n        return\n"
        "    if data.empty:\n        return\n"
        "    sys.exit(4)\n",
        "param:strict",
    ),
    "past a short circuit on something local": (
        "def f(strict):\n"
        "    log = [1]\n"
        "    if not strict:\n        return\n"
        "    log.warning('x') or sys.exit(4)\n",
        "param:strict",
    ),
    # The `if` the exit sits under is nearer than a guard, wherever the guard is.
    "the enclosing if before a guard inside it": (
        "def f(strict, path):\n"
        "    if strict:\n"
        "        if not path:\n            return\n"
        "        sys.exit(4)\n",
        "param:strict",
    ),
    "the enclosing if before a guard inside a loop in it": (
        "def f(cfg, path):\n"
        "    if cfg.strict:\n"
        "        for _ in [1]:\n"
        "            if not path:\n                return\n"
        "            sys.exit(4)\n",
        "config:cfg.strict",
    ),
    "the guard inside a loop under no if": (
        "def f(strict, path):\n"
        "    if not strict:\n        return\n"
        "    for _ in [1]:\n"
        "        if not path:\n            return\n"
        "        sys.exit(4)\n",
        "param:path",
    ),
    "the enclosing case before a guard inside it": (
        "def f(mode, path):\n"
        "    match mode:\n"
        "        case 1:\n"
        "            if not path:\n                return\n"
        "            sys.exit(4)\n",
        "param:mode",
    ),
    # A loop's `continue` on its item does not displace the `if` round the loop.
    "past a loop's own skip": (
        "def f(strict):\n"
        "    if strict:\n"
        "        for item in [1]:\n"
        "            if item.skipped:\n                continue\n"
        "            sys.exit(4)\n",
        "param:strict",
    ),
}


@pytest.mark.parametrize(("body", "control"), NEAREST.values(), ids=NEAREST.keys())
def test_the_nearest_test_that_names_a_lever_is_the_control(
    tmp_path: Path, body: str, control: str
):
    assert _gates(tmp_path, body) == [("f", "sys.exit", 4, control)]


BESIDE = {
    "an attribute of a parameter": (
        "def f(config):\n    if not config.strict:\n        return\n    sys.exit(4)\n",
        "config:config.strict",
    ),
    # `collections.abc` is a module, not something the caller set.
    "a parameter beside a module attribute": (
        "import collections.abc\n"
        "def f(specs):\n"
        "    if isinstance(specs, collections.abc.Sequence):\n        return\n"
        "    sys.exit(4)\n",
        "param:specs",
    ),
    "the object's own state": (
        "class C:\n"
        "    def f(self):\n"
        "        if self._done:\n            return\n"
        "        sys.exit(4)\n",
        "hardcoded",
    ),
    "a local": (
        "def f():\n    opts = [1]\n    if not opts.report:\n        return\n    sys.exit(4)\n",
        "hardcoded",
    ),
    "the class's own state": (
        "class C:\n"
        "    @classmethod\n"
        "    def f(cls):\n"
        "        if cls.done:\n            return\n"
        "        sys.exit(4)\n",
        "hardcoded",
    ),
    # `path.exists` is a method, not a field the caller set: the parameter is the lever.
    "a method called on a parameter, in a guard": (
        "def f(path):\n    if not path.exists():\n        return\n    sys.exit(4)\n",
        "param:path",
    ),
    "a method called on a parameter, in a short circuit": (
        "def f(path):\n    path.exists() or sys.exit(4)\n",
        "param:path",
    ),
    "a field read beside a method call": (
        "def f(cfg):\n    if cfg.check() and not cfg.strict:\n        return\n    sys.exit(4)\n",
        "config:cfg.strict",
    ),
    "a flag, in a guard": (
        "import click\n"
        "@click.command()\n"
        "@click.option('--strict', 'on')\n"
        "def f(on):\n    if not on:\n        return\n    sys.exit(4)\n",
        "flag:--strict",
    ),
    "a call that is not the exit, in a short circuit": (
        "import logging\nlog = logging.getLogger()\n"
        "def f(ok):\n    ok or log.warning('x') or sys.exit(4)\n",
        "param:ok",
    ),
}


@pytest.mark.parametrize(("body", "control"), BESIDE.values(), ids=BESIDE.keys())
def test_a_test_beside_the_exit_names_only_what_the_caller_passes(
    tmp_path: Path, body: str, control: str
):
    assert _gates(tmp_path, body) == [("f", "sys.exit", 4, control)]


def test_an_enclosing_if_still_reads_any_attribute(tmp_path: Path):
    """The stricter reading is for tests beside the exit. The `if` an exit sits under
    names its attribute as before, whatever it hangs off."""
    body = "def f():\n    result = [1]\n    if result.failed:\n        sys.exit(4)\n"

    assert _gates(tmp_path, body) == [("f", "sys.exit", 4, "config:result.failed")]


def test_an_exit_is_not_a_lever_on_the_exit_after_it(tmp_path: Path):
    """Nor an exit at all: nothing after the first exit is evaluated."""
    body = "def f(a):\n    a and sys.exit(2) and sys.exit(3)\n"

    assert _gates(tmp_path, body) == [("f", "sys.exit", 2, "param:a")]


def test_nothing_is_read_after_a_clean_exit_in_a_short_circuit(tmp_path: Path):
    body = "def f(ok):\n    ok and sys.exit(0) and sys.exit(3)\n    ok and os.abort() and quit(5)\n"
    body += "    ok and quit() and sys.exit(7)\n"
    body += "def g(ctx, ok):\n    ok and ctx.exit(0) and sys.exit(8)\n"

    assert _gates(tmp_path, body) == [("f", "os.abort", None, "param:ok")]


def test_a_guard_reaches_a_class_body_below_it(tmp_path: Path):
    body = "def f(strict):\n    if not strict:\n        return\n    class C:\n        sys.exit(4)\n"

    assert _gates(tmp_path, body) == [("f", "sys.exit", 4, "param:strict")]


def test_the_first_exit_of_a_short_circuit_is_the_one_read(tmp_path: Path):
    """An operand that is a call but no exit does not end the reading."""
    body = "def f(a):\n    a and print(1) and sys.exit(3) and sys.exit(5)\n"

    assert _gates(tmp_path, body) == [("f", "sys.exit", 3, "param:a")]


NOT_READ = {
    "an assignment": "def f(ok):\n    x = ok or sys.exit(4)\n    return x\n",
    "an assert": "def f(ok):\n    assert ok or sys.exit(4)\n",
    "an argument": "def f(ok):\n    print(sys.exit(4))\n",
    "a parenthesised operand": "def f(ok, x):\n    x and (ok or sys.exit(4))\n",
    "an operand of a nested operation": "def f(ok, strict):\n    ok or strict and sys.exit(4)\n",
    "a nested conditional expression": (
        "def f(ok, strict):\n    None if ok else sys.exit(4) if strict else None\n"
    ),
    "a method called quit": "def f(app, root):\n    app.quit(4)\n    root.quit()\n",
}


@pytest.mark.parametrize("body", NOT_READ.values(), ids=NOT_READ.keys())
def test_what_the_census_does_not_read_is_not_listed(tmp_path: Path, body: str):
    """The floor the `Gate` docstring states, pinned so it moves on purpose."""
    assert _gates(tmp_path, body) == []


def test_the_text_shows_os_abort_without_an_unknown_argument(tmp_path: Path):
    root = _project(tmp_path, {"cli.py": HEAD + "def f(bad):\n    if bad:\n        os.abort()\n"})

    result = CliRunner().invoke(main, ["conventions", str(root)])

    assert result.exit_code == 0, result.output
    assert "os.abort() " in result.output
    assert "os.abort(?)" not in result.output
    # The control: the census was rendered at all.
    assert "sys.exit(9)" in result.output
