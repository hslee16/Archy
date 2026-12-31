"""A requested transitive pass that gave no verdict always carries its reason (#2195)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs_brief import run_brief
from archy.mcp_runs_check import run_check

_CONFIGS = {
    "required_only": (
        'layers:\n  a:\n    modules: ["pkg.a.**"]\n  b:\n    modules: ["pkg.b.**"]\n'
        'required:\n  - source: "pkg.a.**"\n    must_reach: "pkg.b.y"\n'
    ),
    "floor_only": (
        'layers:\n  a:\n    modules: ["pkg.a.**"]\n  b:\n    modules: ["pkg.b.**"]\n'
        "min_layers_present: 1\n"
    ),
    "violation": (
        'layers:\n  a:\n    modules: ["pkg.a.**"]\n  b:\n    modules: ["pkg.b.**"]\n'
        "forbid:\n  - {from: a, to: b}\n"
    ),
    "no_rules": 'layers:\n  a:\n    modules: ["pkg.a.**"]\n  b:\n    modules: ["pkg.b.**"]\n',
}


def _project(tmp_path: Path, config: str) -> Path:
    for package in ("pkg", "pkg/a", "pkg/b"):
        (tmp_path / package).mkdir(parents=True, exist_ok=True)
        (tmp_path / package / "__init__.py").write_text("")
    (tmp_path / "pkg/a/x.py").write_text("from pkg.b import y\n")
    (tmp_path / "pkg/b/y.py").write_text("y = 1\n")
    (tmp_path / "archy.yaml").write_text(config)
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_package = nosuchpkg\n")
    return tmp_path


@pytest.mark.parametrize("config_name", sorted(_CONFIGS))
def test_check_no_verdict_reason_on_every_surface(tmp_path: Path, config_name: str):
    root = _project(tmp_path, _CONFIGS[config_name])

    mcp = run_check(root, config_path=None, contracts=True).model_dump()
    brief = run_brief(root, top_n=8, with_contracts=True, include_tests=False).model_dump()
    cli_result = CliRunner().invoke(main, ["check", str(root), "--contracts", "--format", "json"])
    assert cli_result.exit_code in (0, 1), cli_result.output
    cli = json.loads(cli_result.stdout)
    text_result = CliRunner().invoke(main, ["check", str(root), "--contracts"])
    assert text_result.exit_code in (0, 1), text_result.output

    for payload in (mcp, brief, cli):
        assert payload["transitive_checked"] is False
        reason = payload["transitive_unverified_reason"]
        assert reason is not None, payload
        assert "produced no transitive verdict" in reason
        assert ".importlinter" in reason
    # The command line text already carries the no-verdict error, but never as null.
    assert (
        "produced no transitive verdict" in text_result.output or "no verdict" in text_result.output
    )
    assert ".importlinter" in text_result.output
    if config_name == "no_rules":
        assert "no rule is declared" in mcp["transitive_unverified_reason"]
        assert "no rule is declared" in brief["transitive_unverified_reason"]
        assert "no rule is declared" in cli["transitive_unverified_reason"]
