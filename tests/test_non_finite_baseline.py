"""A snapshot holding a number that is not finite is refused (#1925)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_payloads import DiffErrorPayload
from archy.mcp_runs_diff import run_diff, run_snapshot
from archy.state_paths import loads_finite
from tests.mcp_helpers import call_tool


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


def test_the_mcp_run_answers_with_the_refusal(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (tmp_path / "base.json").write_text('{"score": NaN}')

    report = run_diff(tmp_path, baseline="base.json")

    assert isinstance(report, DiffErrorPayload)
    assert "`NaN` is not a finite number" in report.error


def test_diff_refuses_an_integer_score_too_large_for_a_float(acyclic_project: Path):
    base = Path(run_snapshot(acyclic_project).baseline_path)
    payload = json.loads(base.read_text())
    payload["score"]["overall"] = 10**400
    base.write_text(json.dumps(payload))

    result = CliRunner().invoke(main, ["diff", str(acyclic_project)])

    assert result.exit_code == 2, result.output
    assert "not a readable archy snapshot" in result.output
    assert "integer too large for a float" in result.output


def test_mcp_refuses_an_integer_component_too_large_for_a_float(acyclic_project: Path):
    base = Path(run_snapshot(acyclic_project).baseline_path)
    payload = json.loads(base.read_text())
    payload["score"]["components"]["depth"] = -(10**400)
    base.write_text(json.dumps(payload))

    report = run_diff(acyclic_project)
    assert isinstance(report, DiffErrorPayload)
    assert "integer too large for a float" in report.error
    _, wire = call_tool(create_server(), "archy_diff", {"path": str(acyclic_project)})
    assert wire is not None
    assert wire.get("result", wire)["error"] == report.error
