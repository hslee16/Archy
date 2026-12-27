"""CLI JSON `coverage` matches the MCP payload's (#796)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main


def test_check_and_brief_json_carry_the_governs_nothing_verdict(tmp_path: Path):
    """Every surface says "this config can never fire", not only text and MCP (#796).

    The CLI JSON key set is compared with the MCP payload's `coverage`, which
    `LayerCoverage.model_dump()` builds, so a new `computed_field` missing from the
    hand-listed CLI dict fails here instead of drifting.
    """
    from archy.mcp_runs_check import run_check

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("from pkg import b\n")
    (tmp_path / "pkg" / "b.py").write_text("X = 1\n")
    (tmp_path / "archy.yaml").write_text(
        "layers:\n  ui:\n    modules: ['other.ui.**']\n  core:\n    modules: ['other.core.**']\n"
        "forbid:\n  - {from: core, to: ui}\n"
    )
    mcp = run_check(tmp_path, config_path=None).model_dump()["coverage"]
    assert mcp["governs_nothing"] is True  # the branch is reached
    for command in ("check", "brief"):
        result = CliRunner().invoke(main, [command, str(tmp_path), "--format", "json"])
        coverage = json.loads(result.output)["coverage"]
        assert coverage["governs_nothing"] is True, command
        assert set(coverage) == set(mcp), command
