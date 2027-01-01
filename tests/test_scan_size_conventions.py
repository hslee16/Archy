"""The conventions-based scans refuse oversized trees before parsing (#789)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import graph_discovery
from archy.cli import main
from archy.conventions import compute_conventions, compute_module_view
from archy.graph import ScanTooLargeError
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_brief, run_conventions, run_module_view
from tests.mcp_helpers import call_tool as _call_tool

CLI_CASES = [
    ["conventions"],
    ["conventions", "--module", "pkg.m1"],
    ["conventions", "--emit-headers"],
    ["conventions", "--emit-headers", "--write"],
    ["conventions", "--emit-headers", "--check"],
    ["brief"],
]
MCP_CASES = [
    ("archy_conventions", {}),
    ("archy_module_view", {"module": "pkg.m1"}),
    ("archy_brief", {}),
]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for i in range(1, 6):
        (pkg / f"m{i}.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "archy.yaml").write_text("max_modules: 2\n", encoding="utf-8")
    score = CliRunner().invoke(main, ["score", str(tmp_path)])
    assert score.exit_code == 2
    assert "Found 6 modules" in score.output and "limit 2" in score.output
    return tmp_path


@pytest.fixture
def no_census(monkeypatch):
    def unexpected_parse(*args, **kwargs):
        pytest.fail("oversized tree reached the census parser")

    monkeypatch.setattr("archy.conventions._collect_all", unexpected_parse)


def _message(project: Path) -> str:
    return (
        f"Found 6 modules under {project} (limit 2). "
        "This is far larger than a typical project and usually means a vendored, cache, or "
        "generated directory is being scanned. Add it to `exclude:` in "
        "archy.yaml, point archy at a narrower path, or raise/disable the limit "
        "with `max_modules:` in archy.yaml (0 disables)."
    )


@pytest.mark.parametrize("args", CLI_CASES)
@pytest.mark.parametrize("fmt", ["text", "json"])
def test_cli_refuses_before_parsing(project: Path, no_census, args: list[str], fmt: str):
    result = CliRunner().invoke(main, [args[0], str(project), *args[1:], "--format", fmt])
    assert result.exit_code == 2
    assert result.output == f"Error: {_message(project)}\n"


@pytest.mark.parametrize("args", CLI_CASES)
@pytest.mark.parametrize("limit", [10, 0])
def test_cli_allows_larger_or_disabled_limit(project: Path, args: list[str], limit: int):
    (project / "archy.yaml").write_text(f"max_modules: {limit}\n", encoding="utf-8")
    if "--check" in args:
        written = CliRunner().invoke(
            main, ["conventions", str(project), "--emit-headers", "--write"]
        )
        assert written.exit_code == 0, written.output
    result = CliRunner().invoke(main, [args[0], str(project), *args[1:]])
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("tool,extra", MCP_CASES)
def test_mcp_refuses_before_parsing(project: Path, no_census, tool: str, extra: dict):
    with pytest.raises(ToolError) as caught:
        _call_tool(create_server(), tool, {"path": str(project), **extra})
    assert _message(project) in str(caught.value)


def _run(tool: str, project: Path):
    if tool == "archy_conventions":
        return run_conventions(project, min_family=2, include_tests=False)
    if tool == "archy_module_view":
        return run_module_view(project, "pkg.m1", include_tests=False)
    return run_brief(project, top_n=8, with_contracts=False, include_tests=False)


@pytest.mark.parametrize("tool,extra", MCP_CASES)
def test_direct_mcp_refuses_before_parsing(project: Path, no_census, tool: str, extra: dict):
    with pytest.raises(ScanTooLargeError) as caught:
        _run(tool, project)
    assert str(caught.value) == _message(project)


@pytest.mark.parametrize("tool,extra", MCP_CASES)
def test_mcp_allows_larger_limit(project: Path, tool: str, extra: dict):
    (project / "archy.yaml").write_text("max_modules: 10\n", encoding="utf-8")
    _run(tool, project)
    _content, wire = _call_tool(create_server(), tool, {"path": str(project), **extra})
    assert isinstance(wire, dict)
    if tool == "archy_module_view":
        assert wire["module"] == "pkg.m1"
    else:
        report = wire["conventions"] if tool == "archy_brief" else wire
        assert report["modules_scanned"] == 6


@pytest.mark.parametrize("module", [None, "pkg.m1"])
def test_library_refuses_before_parsing(project: Path, no_census, module: str | None):
    with pytest.raises(ScanTooLargeError, match=re.escape(_message(project))):
        if module is None:
            compute_conventions(project, max_modules=2)
        else:
            compute_module_view(project, module, max_modules=2)


def test_emit_headers_discovers_the_tree_once(project: Path, monkeypatch):
    """One list serves the census and the headers, so the size guard that passed
    the census also covers what gets written (#1984)."""
    walks = []
    real = graph_discovery._discover

    def counting(*args):
        walks.append(args)
        return real(*args)

    # Every public way to discover goes through `_discover`.
    (project / "archy.yaml").write_text("max_modules: 100\n", encoding="utf-8")
    monkeypatch.setattr(graph_discovery, "_discover", counting)
    result = CliRunner().invoke(main, ["conventions", str(project), "--emit-headers", "--write"])
    assert result.exit_code == 0, result.output
    assert len(walks) == 1


def test_brief_coverage_refuses_if_tree_grows_after_census(project: Path, monkeypatch):
    (project / "archy.yaml").write_text("max_modules: 10\n", encoding="utf-8")

    def growing_census(*args, **kwargs):
        report = compute_conventions(*args, **kwargs)
        for i in range(6, 11):
            (project / "pkg" / f"m{i}.py").write_text("X = 1\n", encoding="utf-8")
        return report

    monkeypatch.setattr("archy.cli_conventions.compute_conventions", growing_census)
    result = CliRunner().invoke(main, ["brief", str(project)])
    assert result.exit_code == 2
    assert result.output.startswith(f"Error: Found 11 modules under {project} (limit 10).")


def test_brief_with_malformed_config_keeps_the_default_ceiling(project: Path, monkeypatch):
    # A malformed archy.yaml cannot name a ceiling, so brief falls back to the
    # default one (#929 keeps the census running); it must not drop the guard.
    (project / "archy.yaml").write_text("layers: 5\n", encoding="utf-8")
    monkeypatch.setattr("archy.cli_conventions.DEFAULT_MAX_MODULES", 2)
    monkeypatch.setattr("archy.mcp_runs_brief.DEFAULT_MAX_MODULES", 2)
    monkeypatch.setattr(
        "archy.conventions._collect_all",
        lambda *a, **k: pytest.fail("oversized tree reached the census parser"),
    )
    result = CliRunner().invoke(main, ["brief", str(project)])
    assert result.exit_code == 2
    assert result.output.startswith(f"Error: Found 6 modules under {project} (limit 2).")
    with pytest.raises(ScanTooLargeError):
        run_brief(project, top_n=8, with_contracts=False, include_tests=False)
