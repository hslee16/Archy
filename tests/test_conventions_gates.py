"""Tests for conventions: gates."""

from __future__ import annotations

import ast
from pathlib import Path

from archy.conventions import compute_conventions
from tests.conventions_helpers import _project


def test_nested_gate_functions_and_methods_remain_in_the_gate_inventory(tmp_path: Path):
    root = _project(
        tmp_path,
        {
            "cli.py": (
                "class Command:\n"
                "    def check(self, strict):\n"
                "        if strict:\n"
                "            raise SystemExit(2)\n"
                "def main():\n"
                "    async def fallback():\n"
                "        raise SystemExit(3)\n"
                "    raise SystemExit(1)\n"
            )
        },
    )
    report = compute_conventions(root)
    assert [(g.function, g.code, g.control) for g in report.gates] == [
        ("check", 2, "param:strict"),
        ("fallback", 3, "hardcoded"),
        ("main", 1, "hardcoded"),
    ]


def test_gate_control_names_the_click_flag(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import click\n"
                "import sys\n"
                "@click.command()\n"
                '@click.option("--strict", is_flag=True)\n'
                "def run(strict):\n"
                "    if strict:\n"
                "        sys.exit(1)\n"
            )
        },
    )
    report = compute_conventions(project)
    gate = next(g for g in report.gates if g.function == "run")
    assert gate.control == "flag:--strict"
    assert gate.kind == "sys.exit"
    assert gate.category == "gate"
    assert gate.code == 1
    assert gate.is_command is True
    assert gate.optional is True
    assert report.gate_modules == ("pkg.cli",)


def test_gate_control_falls_back_to_config_attribute_then_hardcoded(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "a.py": (
                "import sys\n"
                "def gated(config):\n"
                "    if config.fail_on_error:\n"
                "        sys.exit(2)\n"
                "def always():\n"
                "    raise SystemExit(1)\n"
            )
        },
    )
    report = compute_conventions(project)
    by_function = {g.function: g for g in report.gates}
    # `config` is a parameter, but the ATTRIBUTE is the lever a caller sets, so
    # the more specific reading wins over `param:config`.
    assert by_function["gated"].control == "config:config.fail_on_error"
    assert by_function["always"].control == "hardcoded"
    assert by_function["always"].optional is False


def test_finding_exits_and_user_error_exits_are_counted_separately(tmp_path: Path):
    # A `sys.exit(n)` says a FINDING failed (the code IS the result); a raised
    # ClickException says the USER supplied bad input. Pooling them makes the
    # headline count answer a different question than "should my finding gate".
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import click\n"
                "import sys\n"
                "def gate(violations):\n"
                "    if violations:\n"
                "        sys.exit(1)\n"
                "def bad_config(path):\n"
                "    if not path:\n"
                '        raise click.ClickException("no config")\n'
                "def bad_flag(top):\n"
                "    if top < 1:\n"
                '        raise click.UsageError("--top must be >= 1")\n'
            )
        },
    )
    report = compute_conventions(project)
    assert [g.function for g in report.gates] == ["gate"]
    assert sorted(g.function for g in report.errors) == ["bad_config", "bad_flag"]
    assert {g.category for g in report.gates} == {"gate"}
    assert {g.category for g in report.errors} == {"error"}
    # `gate_modules` is about finding-failure only; a module that merely
    # rejects bad input is not a module that gates.
    assert report.gate_modules == ("pkg.cli",)


def test_literal_exit_codes_are_reported_and_computed_ones_are_not(tmp_path: Path):
    # "everything fails with 1" is itself the convention; a computed code has
    # two possible values, so reporting either one would be a lie.
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import sys\n"
                "def fixed():\n"
                "    sys.exit(1)\n"
                "def computed(ok):\n"
                "    sys.exit(0 if ok else 1)\n"
                "def framework():\n"
                "    raise SystemExit(3)\n"
            )
        },
    )
    report = compute_conventions(project)
    codes = {g.function: g.code for g in report.gates}
    assert codes == {"fixed": 1, "computed": None, "framework": 3}
    assert report.gate_codes == (1, 3)


_MATCH_ELSE_ZERO_CLI = (
    "import sys\n"
    "import click\n"
    "def run():\n"
    "    return [1]\n"
    "@click.command()\n"
    '@click.option("--strict", is_flag=True)\n'
    "def check(strict):\n"
    "    match run():\n"
    "        case []:\n"
    "            return\n"
    "        case _:\n"
    "            sys.exit(3)\n"
    "@click.command()\n"
    '@click.option("--strict", is_flag=True)\n'
    "def lint(strict):\n"
    "    if not strict:\n"
    '        print("warn")\n'
    "    else:\n"
    "        sys.exit(1)\n"
    "@click.command()\n"
    '@click.option("--strict", is_flag=True)\n'
    "def lint2(strict):\n"
    "    if strict:\n"
    "        sys.exit(2)\n"
    "@click.command()\n"
    "def version():\n"
    '    print("1.0")\n'
    "    sys.exit(0)\n"
)


def test_fixture_reaches_match_else_and_exit_zero():
    # Guards the fixture itself: each fix below needs its own shape present.
    tree = ast.parse(_MATCH_ELSE_ZERO_CLI)
    kinds = {type(n).__name__ for n in ast.walk(tree)}
    assert "Match" in kinds
    assert any(isinstance(n, ast.If) and n.orelse for n in ast.walk(tree))
    assert "sys.exit(0)" in _MATCH_ELSE_ZERO_CLI


def test_gates_read_match_cases_else_branches_and_skip_exit_zero(tmp_path: Path):
    # Archy#757: an exit under `match` was missed, an `else:` exit lost its
    # guard, and `sys.exit(0)` (success) was counted as a failure gate.
    project = _project(tmp_path, {"cli.py": _MATCH_ELSE_ZERO_CLI})
    report = compute_conventions(project)
    found = {(g.function, g.code, g.control) for g in report.gates}
    assert found == {
        ("check", 3, "hardcoded"),
        ("lint", 1, "flag:--strict"),
        ("lint2", 2, "flag:--strict"),
    }
    assert report.gate_codes == (1, 2, 3)


def _gate_controls(tmp_path: Path, cli_source: str) -> list[tuple[str, str]]:
    """(function, control) of every gate in a project whose `cli.py` is `cli_source`."""
    report = compute_conventions(_project(tmp_path, {"cli.py": cli_source}))
    return [(g.function, g.control) for g in report.gates]


def test_match_guard_names_the_lever(tmp_path: Path):
    source = (
        "import sys\n"
        "def gate(result, strict):\n"
        "    match result:\n"
        "        case [_, *_] if strict:\n"
        "            sys.exit(1)\n"
    )
    assert _gate_controls(tmp_path, source) == [("gate", "param:strict")]


def test_match_subject_flag_is_named_under_a_guard(tmp_path: Path):
    source = (
        "import sys\n"
        "import click\n"
        "@click.command()\n"
        '@click.option("--mode")\n'
        "def gate(mode):\n"
        "    found = [1]\n"
        "    match mode:\n"
        '        case "strict" if found:\n'
        "            sys.exit(1)\n"
    )
    assert _gate_controls(tmp_path, source) == [("gate", "flag:--mode")]


def test_typer_and_click_exit_report_the_status_instead_of_a_user_error(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import click\n"
                "import typer\n"
                "def version_callback():\n"
                "    raise typer.Exit()\n"
                "def success():\n"
                "    raise typer.Exit(code=0)\n"
                "def check(bad):\n"
                "    if bad:\n"
                "        raise typer.Exit(code=1)\n"
                "def lint():\n"
                "    raise typer.Exit(2)\n"
                "def computed(status):\n"
                "    raise click.exceptions.Exit(code=status)\n"
            )
        },
    )
    report = compute_conventions(project)
    assert [(g.function, g.kind, g.code) for g in report.gates] == [
        ("check", "Exit", 1),
        ("computed", "Exit", None),
        ("lint", "Exit", 2),
    ]
    assert report.errors == ()
    assert report.gate_codes == (1, 2)
    assert report.gate_modules == ("pkg.cli",)


def test_success_exits_are_not_gates_even_with_a_keyword_code(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import sys\n"
                "def bare():\n"
                "    sys.exit()\n"
                "def none():\n"
                "    sys.exit(None)\n"
                "def raised():\n"
                "    raise SystemExit\n"
                "def raised_zero():\n"
                "    raise SystemExit(0)\n"
                "def ctx_default(ctx):\n"
                "    ctx.exit()\n"
                "def ctx_zero(ctx):\n"
                "    ctx.exit(code=0)\n"
                "def ctx_keyword(ctx):\n"
                "    ctx.exit(code=2)\n"
                "def float_zero():\n"
                "    sys.exit(0.0)\n"
                "def two_args():\n"
                '    raise SystemExit(0, "x")\n'
                "def message():\n"
                '    sys.exit("failed")\n'
            )
        },
    )
    report = compute_conventions(project)
    # `sys.exit(0.0)` exits 1: only an int sets the status.
    assert sorted(g.function for g in report.gates) == [
        "ctx_keyword",
        "float_zero",
        "message",
        "two_args",
    ]
    by_fn = {g.function: g for g in report.gates}
    assert by_fn["ctx_keyword"].code == 2
    assert by_fn["two_args"].code is None
    assert 0 not in report.gate_codes


def test_class_body_inside_function_reports_exit_without_double_counting_methods(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import sys\n"
                "def outer():\n"
                "    class Inner:\n"
                "        sys.exit(19)\n"
                "        def method(self):\n"
                "            sys.exit(20)\n"
            )
        },
    )
    gates = compute_conventions(project).gates
    assert sorted((g.function, g.code) for g in gates) == [
        ("method", 20),
        ("outer", 19),
    ]


def test_class_body_inside_guarded_function_keeps_enclosing_guard(tmp_path: Path):
    project = _project(
        tmp_path,
        {
            "cli.py": (
                "import sys\n"
                "def guarded(strict):\n"
                "    if strict:\n"
                "        class A:\n"
                "            sys.exit(8)\n"
            )
        },
    )
    report = compute_conventions(project)
    assert [(g.function, g.control, g.code) for g in report.gates] == [
        ("guarded", "param:strict", 8),
    ]
