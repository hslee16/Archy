"""The optional path arguments of the MCP tools stay inside the project."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from archy.mcp import create_server
from tests.mcp_helpers import call_tool

_ARGUMENTS = [
    ("archy_check", "config_path", {}),
    ("archy_check", "contracts_config_path", {"contracts": True}),
    ("archy_diff", "baseline", {}),
    ("archy_dsm", "baseline_path", {}),
]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "__init__.py").write_text("")
    (root / "archy.yaml").write_text("layers:\n  a:\n    modules: ['proj']\n")
    (tmp_path / "secret.txt").write_text("SENTINEL value: [\n")
    return root


@pytest.mark.parametrize("target", _ARGUMENTS, ids=[f"{t}-{a}" for t, a, _ in _ARGUMENTS])
@pytest.mark.parametrize("how", ["absolute", "dotdot", "missing", "link"])
def test_a_path_argument_outside_the_project_is_refused(
    project: Path, target: tuple[str, str, dict], how: str
) -> None:
    tool, argument, extra = target
    if how == "link" and sys.platform == "win32":
        pytest.skip("symlinks need privileges on Windows")
    value = {
        "absolute": str(project.parent / "secret.txt"),
        "dotdot": "../secret.txt",
        "missing": "../absent.txt",
        "link": "inner",
    }[how]
    if how == "link":
        (project / "inner").symlink_to(project.parent / "secret.txt")
    with pytest.raises(Exception, match="must be a path inside `path` or its repository") as caught:
        call_tool(create_server(), tool, {"path": str(project), argument: value, **extra})
    assert "SENTINEL" not in str(caught.value)


def test_a_path_argument_inside_the_project_is_read(project: Path) -> None:
    other = project / "conf" / "other.yaml"
    other.parent.mkdir()
    other.write_text("layers:\n  a:\n    modules: ['proj']\n")
    for value in ("conf/other.yaml", str(other)):
        result = call_tool(
            create_server(), "archy_check", {"path": str(project), "config_path": value}
        )
        assert "other.yaml" in str(result)


def test_a_subdirectory_may_name_a_config_elsewhere_in_its_repository(project: Path) -> None:
    (project.parent / ".git").mkdir()
    shared = project.parent / "shared.yaml"
    shared.write_text("layers:\n  a:\n    modules: ['proj']\n")

    result = call_tool(
        create_server(), "archy_check", {"path": str(project), "config_path": "../shared.yaml"}
    )

    assert "shared.yaml" in str(result)
