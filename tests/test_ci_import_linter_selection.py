"""The import-linter range legs select their tests by what they reach, not by name (#1887)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.import_linter_selection import uses_import_linter
from tests.mcp_selection import uses_mcp_sdk

ROOT = Path(__file__).resolve().parent.parent


# Assembled, so a search for the real spellings does not land on this table.
@pytest.mark.parametrize(
    "line",
    [
        "from archy.{c} import run_{c}",
        "from archy import {c}_coverage",
        'CliRunner().invoke(main, ["{c}", str(project)])',
        'CliRunner().invoke(main, ["check", ".", "--{c}"])',
        "result = run_check(path, {c}=True)",
        'pytest.importorskip("import{l}")',
        "import gr{i}",
        "# needs the Import-{L} extra",
    ],
)
def test_a_file_that_reaches_import_linter_is_selected(tmp_path, line):
    path = tmp_path / "test_anything.py"
    path.write_text(line.format(c="contr" + "acts", l="linter", i="imp", L="Linter"))

    assert uses_import_linter(path)


def test_a_file_that_does_not_is_left_out(tmp_path):
    path = tmp_path / "test_graph.py"
    path.write_text("from archy.graph import build_graph\nKIND = 'contract'\nprint('linter')\n")

    assert not uses_import_linter(path)


def test_only_the_modules_the_selection_names_import_it():
    """The selection rests on this: a test reaches import-linter through a
    module whose name says so, so a test file cannot use one without the word."""
    statement = re.compile(r"^\s*(?:from|import) (?:importlinter|grimp)\b", re.MULTILINE)
    importers = sorted(
        path.name
        for path in (ROOT / "src" / "archy").rglob("*.py")
        if statement.search(path.read_text(encoding="utf-8"))
    )

    assert len(importers) >= 3, importers  # or the pattern found nothing to check
    word = "contr" + "acts"
    assert [name for name in importers if not name.startswith(word)] == []


def test_the_file_told_apart_from_the_mcp_marker_is_not_an_mcp_file():
    assert not uses_mcp_sdk(ROOT / "tests" / "test_cli_check.py")


def test_the_marker_reaches_pytest_selection():
    files = ["tests/test_contracts_zero.py", "tests/test_cli_check.py", "tests/test_dsm.py"]
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "import_linter", *files],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert "test_contracts_zero.py::" in out
    # Reaches import-linter and not the MCP surface, so the other marker's
    # predicate would leave it out.
    assert "test_cli_check.py::" in out
    assert "test_dsm.py::" not in out


def test_the_range_legs_run_the_marker_and_names_no_files():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    [command] = [
        line.strip() for line in workflow.splitlines() if "uv run --no-sync pytest" in line
    ]

    assert command == "run: uv run --no-sync pytest -m import_linter -q -rs"
