"""`archy_conventions` sends the ranked cut its description promises (#1562)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.mcp_helpers import call_tool

FAMILIES = 15


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """`FAMILIES` class-name families, each two classes in its own module."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    for n in range(FAMILIES):
        suffix = f"Kind{chr(ord('a') + n)}"
        (package / f"m{n}.py").write_text(
            f"class First{suffix}:\n    pass\n\n\nclass Second{suffix}:\n    pass\n"
        )
    return tmp_path


def _wire(path: Path, **args: object) -> dict:
    _content, wire = call_tool(create_server(), "archy_conventions", {"path": str(path), **args})
    assert wire is not None
    return wire.get("result", wire)


@pytest.mark.parametrize(("args", "rows"), [({}, 12), ({"top_n": 3}, 3), ({"top_n": 99}, FAMILIES)])
def test_the_ranked_sections_are_cut_and_counted(project: Path, args: dict, rows: int):
    wire = _wire(project, **args)

    assert len(wire["naming"]) == rows
    assert wire["totals"]["naming"] == FAMILIES
    assert wire["top_n"] == args.get("top_n", 12)


def test_the_tool_and_the_command_line_send_the_same_payload(project: Path):
    result = CliRunner().invoke(main, ["conventions", str(project), "--format", "json"])

    wire = _wire(project)

    assert len(wire["naming"]) == 12
    assert json.loads(result.stdout) == json.loads(json.dumps(wire))


def test_the_tool_keeps_every_registry_name_and_the_command_line_caps_them(tmp_path: Path):
    codes = "".join(f'CODE_{n} = Code("name-{n}", "d")\n' for n in range(9))
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "codes.py").write_text(
        f"class Code:\n    def __init__(self, name, desc):\n        pass\n\n{codes}"
    )

    result = CliRunner().invoke(main, ["conventions", str(tmp_path), "--format", "json"])

    assert len(_wire(tmp_path)["registries"][0]["literal_names"]) == 9
    assert len(json.loads(result.stdout)["registries"][0]["literal_names"]) == 6


def test_a_top_n_below_one_is_refused(project: Path):
    with pytest.raises(ToolError, match="top_n must be >= 1; got 0"):
        _wire(project, top_n=0)
