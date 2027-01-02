"""The mcp 2.x CI job selects its tests by what they touch, not by name (#847)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.mcp_selection import uses_mcp_sdk

ROOT = Path(__file__).resolve().parent.parent


# The import lines are assembled so this file is not itself selected by them.
@pytest.mark.parametrize(
    "line",
    [
        "from {pkg}.mcp_runs import run_check",
        "import {pkg}.mcp",
        "from {pkg} import mcp_runs",
        "from {pkg} import (\n    graph,\n    mcp,\n)",
        "from tests.{helpers} import call",
        "server = {factory}()",
        "    from mc{p} import ClientSession",
        'pytest.importorskip("mc{p}.types")',
        'run([sys.executable, "-m", "{pkg}.cli", "mc{p}"])',
        'CliRunner().invoke(main, ["mc{p}"])',
    ],
)
def test_a_file_that_touches_the_mcp_surface_is_selected(tmp_path, line):
    path = tmp_path / "test_anything.py"
    path.write_text(
        line.format(pkg="archy", helpers="mcp_" + "helpers", factory="create_" + "server", p="p")
    )

    assert uses_mcp_sdk(path)


def test_a_file_that_does_not_is_left_out_unless_its_name_says_mcp(tmp_path):
    body = "from archy.graph import build_graph\nCLIENTS = ['mcpServers']\n"
    plain, named = tmp_path / "test_graph.py", tmp_path / "test_mcp_new.py"
    plain.write_text(body)
    named.write_text(body)

    assert not uses_mcp_sdk(plain)
    assert uses_mcp_sdk(named)


def test_the_marker_reaches_pytest_selection():
    """The two files that once had to be listed by hand, and one that never should be."""
    files = [
        "tests/test_config_unknown_keys.py",
        "tests/test_qualname_collision.py",
        "tests/test_dsm.py",
    ]
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "mcp_sdk", *files],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert "test_config_unknown_keys.py::" in out
    assert "test_qualname_collision.py::" in out
    assert "test_dsm.py::" not in out


def test_the_2x_job_runs_the_marker_and_names_no_files():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    [command] = [
        line.strip() for line in workflow.splitlines() if ".venv-mcp2/bin/python -m pytest" in line
    ]

    assert command == "run: .venv-mcp2/bin/python -m pytest -m mcp_sdk -q -rs"
