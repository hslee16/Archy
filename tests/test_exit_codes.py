"""A refusal exits 2 and a finding exits 1, on every gate command (#1189).

A script that gates on `archy check` must be able to tell "found a violation"
from "could not look". Each refusal is paired with a control that finds
something real, so a command that exits 2 for everything goes red too.
"""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_app import Refusal


def _project(tmp_path: Path, *, cyclic: bool = False) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("from pkg import b\n" if cyclic else "X = 1\n", encoding="utf-8")
    (pkg / "b.py").write_text("from pkg import a\n" if cyclic else "Y = 1\n", encoding="utf-8")
    return tmp_path


def test_refusal_is_a_click_exception_that_exits_2():
    assert issubclass(Refusal, click.ClickException)
    assert Refusal.exit_code == 2


@pytest.mark.parametrize("command", ["check", "cycles", "score", "graph"])
def test_malformed_config_is_a_refusal(tmp_path: Path, command: str):
    root = _project(tmp_path)
    (root / "archy.yaml").write_text("layers: [unclosed\n", encoding="utf-8")
    result = CliRunner().invoke(main, [command, str(root)])
    assert result.exit_code == 2, result.output


def test_unresolvable_since_ref_is_a_refusal(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "no-such-ref"])
    assert result.exit_code == 2, result.output


def test_missing_baseline_is_a_refusal(tmp_path: Path):
    root = _project(tmp_path)
    missing = tmp_path / "nope.json"
    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(missing)])
    assert result.exit_code == 2, result.output


def test_malformed_baseline_is_a_refusal(tmp_path: Path):
    root = _project(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(bad)])
    assert result.exit_code == 2, result.output


def test_a_scan_over_max_modules_is_a_refusal(tmp_path: Path):
    root = _project(tmp_path)
    (root / "archy.yaml").write_text("max_modules: 1\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["score", str(root)])
    assert result.exit_code == 2, result.output


def test_a_real_finding_still_exits_1(tmp_path: Path):
    root = _project(tmp_path, cyclic=True)
    result = CliRunner().invoke(main, ["cycles", str(root), "--strict"])
    assert "pkg.a" in result.output, "fixture must contain the cycle"
    assert result.exit_code == 1, result.output


def test_a_clean_project_exits_0(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["cycles", str(root), "--strict"])
    assert result.exit_code == 0, result.output
