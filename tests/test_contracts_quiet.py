"""import-linter's spinner and progress bar never reach the caller's streams (#1695).

`FORCE_COLOR`, set to anything including `0`, makes rich treat a pipe as a terminal,
so both were written to stdout ahead of the JSON. Each run is a subprocess because
rich reads the variable when its consoles are built.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("importlinter")


def _project(root: Path) -> Path:
    (root / "app").mkdir()
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "low.py").write_text("", encoding="utf-8")
    (root / "app" / "high.py").write_text("from app import low\n", encoding="utf-8")
    (root / "archy.yaml").write_text(
        "layers:\n"
        '  low: {modules: ["app.low"]}\n'
        '  high: {modules: ["app.high"]}\n'
        "forbid:\n"
        "  - {from: low, to: high}\n",
        encoding="utf-8",
    )
    return root


COMMANDS = [["contracts"], ["check", "--contracts"], ["brief", "--contracts"]]


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("force_color", ["0", "1"])
def test_json_stdout_is_only_the_payload(tmp_path: Path, command: list[str], force_color: str):
    result = subprocess.run(
        [sys.executable, "-m", "archy.cli", *command, str(_project(tmp_path)), "--format", "json"],
        env={**os.environ, "FORCE_COLOR": force_color},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0, result.stderr
    json.loads(result.stdout)
    assert "Checking contracts" not in result.stderr
    assert "Building graph" not in result.stderr


def test_the_consoles_are_given_back_as_they_were():
    """A caller that uses rich after a contracts run must not find it muted."""
    import rich
    from importlinter.application import output

    from archy.contracts import _silenced_consoles

    before = (rich.get_console().quiet, output.console.quiet)
    with pytest.raises(RuntimeError), _silenced_consoles():
        assert rich.get_console().quiet and output.console.quiet
        raise RuntimeError("the run failed")

    assert (rich.get_console().quiet, output.console.quiet) == before
