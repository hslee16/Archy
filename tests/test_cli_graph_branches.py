"""Branches of `affected`, `dsm` and `render` that no other test pins."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from tests.cli_helpers import _make_app_with_test_module


def test_affected_without_files_or_stdin_is_a_usage_error(tmp_path: Path):
    _make_app_with_test_module(tmp_path)
    result = CliRunner().invoke(main, ["affected", str(tmp_path)])
    assert result.exit_code == 2
    assert "No changed files provided" in result.output


def test_affected_stdin_skips_blank_lines(tmp_path: Path):
    _make_app_with_test_module(tmp_path)
    result = CliRunner().invoke(
        main, ["affected", str(tmp_path), "--stdin", "--json"], input="app/core.py\n\n   \n"
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["impacted_tests"]


def test_render_trend_refuses_last_zero(tmp_path: Path):
    result = CliRunner().invoke(main, ["render", str(tmp_path), "--view", "trend", "--last", "0"])
    assert result.exit_code == 1
    assert "last" in result.output


def test_render_to_stdout_has_no_extra_newline(tmp_path: Path):
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    plain = CliRunner().invoke(main, ["render", str(tmp_path)])
    out = tmp_path / "out.html"
    CliRunner().invoke(main, ["render", str(tmp_path), "--out", str(out)])
    assert plain.stdout == out.read_text(encoding="utf-8")


def test_render_out_reports_written_path_on_stderr_only(tmp_path: Path):
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    out = tmp_path / "out.html"
    result = CliRunner().invoke(main, ["render", str(tmp_path), "--out", str(out)])
    assert result.exit_code == 0
    assert result.stdout == ""
    assert f"Wrote {out}" in result.stderr


def test_dsm_weight_calls_reaches_the_builder(tmp_path: Path):
    (tmp_path / "a.py").write_text("from b import f\nf()\nf()\nf()\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    runner = CliRunner()
    cells = {}
    for weight in ("imports", "calls"):
        result = runner.invoke(main, ["dsm", str(tmp_path), "--format", "json", "--weight", weight])
        assert result.exit_code == 0, result.output
        cells[weight] = json.loads(result.stdout)
    assert cells["imports"] != cells["calls"]
