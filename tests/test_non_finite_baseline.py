"""A snapshot holding a number that is not finite is refused (#1925)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_payloads import DiffErrorPayload
from archy.mcp_runs_diff import run_diff
from archy.state_paths import loads_finite


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
def test_a_non_finite_number_is_refused(literal: str):
    with pytest.raises(ValueError, match="is not a finite number"):
        loads_finite(f'{{"x": {literal}}}')


def test_ordinary_numbers_are_read():
    assert loads_finite('{"a": 1.5, "b": 2, "c": -1e3}') == {"a": 1.5, "b": 2, "c": -1000.0}


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "1e999"])
def test_diff_refuses_the_baseline(tmp_path: Path, literal: str):
    pkg = tmp_path / "t" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    base = tmp_path / "base.json"
    runner = CliRunner()
    assert runner.invoke(main, ["snapshot", str(tmp_path / "t"), "--out", str(base)]).exit_code == 0
    payload = json.loads(base.read_text())
    payload["score"]["overall"] = "PLACEHOLDER"
    base.write_text(json.dumps(payload).replace('"PLACEHOLDER"', literal))

    result = runner.invoke(main, ["diff", str(tmp_path / "t"), "--baseline", str(base)])

    assert result.exit_code == 2, result.output
    assert f"`{literal}` is not a finite number" in result.output
    assert "not a readable archy snapshot" in result.output


def test_dsm_refuses_the_saved_matrix(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    saved = tmp_path / "dsm.json"
    runner = CliRunner()
    dumped = runner.invoke(main, ["dsm", str(tmp_path), "--format", "json"])
    assert dumped.exit_code == 0, dumped.output
    saved.write_text(dumped.stdout.rstrip().removesuffix("}") + ', "extra": NaN}')

    result = runner.invoke(main, ["dsm", str(tmp_path), "--diff", str(saved)])

    assert result.exit_code == 2, result.output
    assert "`NaN` is not a finite number" in result.output


def test_the_mcp_run_answers_with_the_refusal(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (tmp_path / "base.json").write_text('{"score": NaN}')

    report = run_diff(tmp_path, baseline="base.json")

    assert isinstance(report, DiffErrorPayload)
    assert "`NaN` is not a finite number" in report.error
