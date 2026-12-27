"""A cycle that absorbs a module got worse; it is not reported as resolved (#1560)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

OLD = ["pkg.a", "pkg.b"]


@pytest.fixture
def grown(tmp_path: Path) -> Path:
    """`a` and `b` import each other at HEAD; the working tree pulls `h` into the loop."""
    init_git_repo(tmp_path)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("import pkg.b\n")
    (tmp_path / "pkg" / "b.py").write_text("import pkg.a\n")
    (tmp_path / "pkg" / "h.py").write_text("import pkg.a\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "pkg" / "a.py").write_text("import pkg.b\nimport pkg.h\n")
    return tmp_path


def _assert_grown(payload: dict) -> None:
    cycles = payload["cycles"]
    assert [c["modules"] for c in cycles["added"]] == [[*OLD, "pkg.h"]]
    assert [c["modules"] for c in cycles["grown"]] == [OLD]
    assert cycles["resolved"] == []


def _improvements(payload: dict) -> list[str]:
    return [item["kind"] for item in payload["summary"]["top_improvements"]]


def test_diff_json(grown: Path):
    result = CliRunner().invoke(main, ["diff", str(grown), "--since", "HEAD", "--format", "json"])

    payload = json.loads(result.stdout)

    _assert_grown(payload)
    assert "cycle_resolved" not in _improvements(payload)


def test_diff_text(grown: Path):
    result = CliRunner().invoke(main, ["diff", str(grown), "--since", "HEAD"])

    assert "# cycles: +1 added, -0 resolved" in result.output
    assert "~ cycle (now part of a larger one): pkg.a, pkg.b" in result.output
    assert "cycle resolved" not in result.output


def test_diff_over_mcp(grown: Path):
    _content, wire = call_tool(create_server(), "archy_diff", {"path": str(grown), "since": "HEAD"})

    assert wire is not None
    payload = wire.get("result", wire)
    _assert_grown(payload)
    assert "cycle_resolved" not in _improvements(payload)


def test_score_comparison_names_it_and_counts_nothing_resolved(grown: Path):
    result = CliRunner().invoke(main, ["score", str(grown), "--compare-to", "HEAD"])

    assert "Now part of a larger cycle" in result.output
    assert "Resolved" not in result.output


def test_a_cycle_that_only_loses_a_module_is_still_resolved(grown: Path):
    git(grown, "add", ".")
    git(grown, "commit", "-qm", "three")
    (grown / "pkg" / "a.py").write_text("import pkg.b\n")

    result = CliRunner().invoke(main, ["diff", str(grown), "--since", "HEAD", "--format", "json"])

    cycles = json.loads(result.stdout)["cycles"]
    assert [c["modules"] for c in cycles["resolved"]] == [[*OLD, "pkg.h"]]
    assert cycles["grown"] == []


def test_simulate_says_the_same(grown: Path):
    git(grown, "checkout", "-q", "--", "pkg/a.py")

    result = CliRunner().invoke(
        main, ["simulate", str(grown), "--add", "pkg.a:pkg.h", "--format", "json"]
    )

    cycles = json.loads(result.stdout)["cycles"]
    assert [c["modules"] for c in cycles["grown"]] == [OLD]
    assert cycles["resolved"] == []


def test_simulate_text_names_the_cycle_that_grew(grown: Path):
    git(grown, "checkout", "-q", "--", "pkg/a.py")

    result = CliRunner().invoke(main, ["simulate", str(grown), "--add", "pkg.a:pkg.h"])

    assert "# now part of a larger cycle:\n  ~ pkg.a, pkg.b" in result.output
