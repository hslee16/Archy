"""A directory the scan cannot list is named by every tool built from it (#1971)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

_LOCKED = "pkg/locked"


@pytest.fixture
def gaps(tmp_path: Path) -> Iterator[Path]:
    files = {
        "pkg/__init__.py": "",
        "pkg/engine.py": "from pkg import view\n",
        "pkg/view.py": "from pkg import engine\n",
        "pkg/locked/__init__.py": "",
        "pkg/locked/secret.py": "from pkg import engine\n",
    }
    for name, code in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(code)
    locked = tmp_path / _LOCKED
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        locked.chmod(0o755)
        pytest.skip("this user reads a directory with no permissions")
    yield tmp_path
    locked.chmod(0o755)


_TOOLS = [
    ("archy_brief", {}),
    ("archy_conventions", {}),
    ("archy_graph", {}),
    ("archy_graph", {"response_format": "full"}),
    ("archy_graph", {"focus": ["pkg.engine"]}),
    ("archy_graph", {"response_format": "full", "max_nodes": 1}),
    ("archy_dsm", {}),
    ("archy_dsm", {"response_format": "full"}),
    ("archy_simulate", {"add": [{"from": "pkg.view", "to": "pkg"}]}),
    ("archy_snapshot", {}),
    ("archy_duplicates", {}),
    ("archy_what_to_refactor_next", {}),
]


@pytest.mark.parametrize(("tool", "arguments"), _TOOLS)
def test_a_tool_names_the_directory(gaps: Path, tool: str, arguments: dict):
    _content, wire = call_tool(create_server(), tool, {"path": str(gaps)} | arguments)

    assert wire is not None
    assert wire.get("result", wire)["unreadable_dirs"] == [_LOCKED]


_COMMANDS = [
    ["brief"],
    ["conventions"],
    ["graph"],
    ["dsm"],
    ["duplicates"],
    ["what-to-refactor-next"],
    ["simulate", "--add", "pkg.view:pkg"],
]


@pytest.mark.parametrize("command", _COMMANDS, ids=lambda c: c[0])
def test_a_command_names_the_directory_in_text_and_json(gaps: Path, command: list[str]):
    args = [command[0], str(gaps), *command[1:]]

    text = CliRunner().invoke(main, args).stdout
    as_json = CliRunner().invoke(main, [*args, "--format", "json"]).stdout

    assert f"# could not list: {_LOCKED};" in text
    assert json.loads(as_json)["unreadable_dirs"] == [_LOCKED]


def test_snapshot_text_names_the_directory(gaps: Path):
    assert (
        f"# could not list: {_LOCKED};" in CliRunner().invoke(main, ["snapshot", str(gaps)]).stdout
    )


def test_a_readable_tree_adds_no_line(tmp_path: Path):
    (tmp_path / "a.py").write_text("")

    assert "could not list" not in CliRunner().invoke(main, ["graph", str(tmp_path)]).stdout
