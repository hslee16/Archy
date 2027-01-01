"""A history row says which archy scored it, on disk and on both `trend` surfaces."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy import __version__
from archy.cli import main
from archy.history import read
from archy.mcp_runs import run_trend


def _record(project: Path) -> Path:
    package = project / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "a.py").write_text("from pkg import b\n")
    (package / "b.py").write_text("")
    result = CliRunner().invoke(main, ["score", str(project), "--record"])
    assert result.exit_code == 0, result.output
    return project / ".archy" / "history.jsonl"


def test_a_recorded_row_carries_the_version_to_every_surface(tmp_path: Path) -> None:
    history = _record(tmp_path)

    stored = json.loads(history.read_text())
    cli = CliRunner().invoke(main, ["trend", str(tmp_path), "--format", "json"])
    mcp = run_trend(tmp_path, last_n=1).rows[0].model_dump()

    assert stored["archy_version"] == __version__
    assert json.loads(cli.stdout)[0]["archy_version"] == __version__
    assert mcp["archy_version"] == __version__


def test_a_row_written_without_a_version_reads_as_unknown(tmp_path: Path) -> None:
    history = _record(tmp_path)
    row = json.loads(history.read_text())
    del row["archy_version"]
    history.write_text(json.dumps(row) + "\n")

    assert [r.archy_version for r in read(history)] == [None]
