"""The gates census reads the ordinary spellings of an exit, not only a bare call (#1862).

Every fixture carries `control`, a plain `sys.exit(9)`, and every assertion lists it:
a fixture that stopped reaching the census would lose that row too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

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
    "continue": (
        "    for item in [1]:\n        if not strict:\n            continue\n        sys.exit(4)\n",
        "param:strict",
    ),
    "break": (
        "    while True:\n        if not strict:\n            break\n        sys.exit(4)\n",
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
        "    for item in [1]:\n        if not strict:\n            continue\n    sys.exit(4)\n"
    ),
    # Turning this test on swaps one failure for another: no lever on the exit.
    "a body that raises": "    if not strict:\n        raise ValueError('x')\n    sys.exit(4)\n",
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


def test_a_guard_that_exits_is_a_gate_of_its_own_and_no_lever_on_the_next(tmp_path: Path):
    body = "def f(strict):\n    if not strict:\n        sys.exit(2)\n    sys.exit(4)\n"

    assert _gates(tmp_path, body) == [
        ("f", "sys.exit", 4, "hardcoded"),
        ("f", "sys.exit", 2, "param:strict"),
    ]
