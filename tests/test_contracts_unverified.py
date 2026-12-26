"""When a direct check should and should not report `transitive_unverified_reason`."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.graph import build_graph
from archy.layers import compute_coverage, contracts_unverified, find_violations, load_config
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs_check import run_check
from tests.cli_helpers import _invoke_json, _make_acyclic_project


def _project(root: Path, *, violating: bool) -> Path:
    """core -> ui is forbidden; `app/other.py` is under the root but in no layer."""
    for layer in ("ui", "core"):
        (root / "app" / layer).mkdir(parents=True)
        (root / "app" / layer / "__init__.py").write_text("")
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "ui" / "x.py").write_text("X = 1\n")
    (root / "app" / "core" / "y.py").write_text(
        "from app.ui import x\n" if violating else "Y = 1\n"
    )
    (root / "app" / "other.py").write_text("Z = 1\n")
    (root / "archy.yaml").write_text(
        "layers:\n  ui: {modules: [app.ui.**]}\n  core: {modules: [app.core.**]}\n"
        "forbid:\n  - {from: core, to: ui}\n"
    )
    return root


def _checked(root: Path) -> dict:
    payload = run_check(root, config_path=None)
    assert isinstance(payload, CheckPayload)
    return payload.model_dump()


def test_a_concrete_violation_suppresses_the_unverified_hint(tmp_path: Path):
    dumped = _checked(_project(tmp_path, violating=True))
    assert len(dumped["violations"]) == 1  # the fixture reaches the suppression
    assert dumped["coverage"]["unlayered_modules"]  # and would otherwise say "unverified"
    assert dumped["transitive_unverified_reason"] is None


def test_the_same_project_without_the_violation_does_say_unverified(tmp_path: Path):
    """Control: the reason is not simply always absent."""
    dumped = _checked(_project(tmp_path, violating=False))
    assert dumped["violations"] == ()
    assert dumped["coverage"]["unlayered_modules"]
    assert dumped["transitive_unverified_reason"]


@pytest.fixture
def fully_governed(tmp_path: Path) -> Path:
    """The one edge goes from cli to core. Only the reverse is forbidden (#2010)."""
    root = _make_acyclic_project(tmp_path)
    (root / "archy.yaml").write_text(
        "layers:\n  cli: {modules: [pkg, pkg.a]}\n  core: {modules: [pkg.b]}\n"
        "forbid:\n  - {from: core, to: cli}\n"
    )
    return root


def test_full_edge_coverage_verifies_a_clean_forbid_rule(fully_governed: Path):
    config = load_config(fully_governed / "archy.yaml")
    graph = build_graph(fully_governed)
    coverage = compute_coverage(graph, config)
    violations = find_violations(graph, config)
    assert config.forbid
    assert coverage.edges_governed == coverage.edges_total == 1
    assert not violations
    assert contracts_unverified(config, coverage, violations) is False


def test_fully_governed_check_json_has_no_unverified_reason(fully_governed: Path):
    payload = _invoke_json(["check", str(fully_governed), "--format", "json"])
    assert payload["passed"] is True
    assert payload["transitive_unverified_reason"] is None


def test_fully_governed_mcp_check_has_no_unverified_reason(fully_governed: Path):
    payload = _checked(fully_governed)
    assert payload["passed"] is True
    assert payload["transitive_unverified_reason"] is None


def test_fully_governed_check_text_has_no_coverage_warning(fully_governed: Path):
    result = CliRunner().invoke(main, ["check", str(fully_governed)])
    assert result.exit_code == 0, result.output
    assert "1 of 1 internal edges" in result.output
    assert "too little" not in result.output
