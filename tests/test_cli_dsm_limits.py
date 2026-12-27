"""The ASCII size limit applies to the filtered DSM and leaves JSON available (#1561)."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from tests.cli_helpers import _dsm_json, _make_three_module_project


def test_dsm_ascii_rejects_oversized_with_helpful_message(tmp_path: Path):
    project = _make_three_module_project(tmp_path)
    result = CliRunner().invoke(main, ["dsm", str(project), "--max-nodes", "3"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "exceeds max_nodes=3" in result.stderr
    assert "--focus" in result.stderr
    assert "--format=json" in result.stderr


def test_dsm_ascii_accepts_exact_limit_after_focus(tmp_path: Path):
    project = _make_three_module_project(tmp_path)
    result = CliRunner().invoke(
        main, ["dsm", str(project), "--max-nodes", "2", "--focus", "pkg.a", "--focus-depth", "1"]
    )
    assert result.exit_code == 0
    assert "DSM (n=2," in result.stdout


def test_dsm_json_is_not_capped_by_ascii_limit(tmp_path: Path):
    project = _make_three_module_project(tmp_path)
    # The package itself is the fourth module.
    assert len(_dsm_json(project, "--max-nodes", "3")["ordering"]) == 4
