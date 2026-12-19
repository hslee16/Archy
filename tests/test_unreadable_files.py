"""A `.py` file that exists but cannot be read is reported, not dropped (#800)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from archy.graph import UnparsedFileWarning, build_graph
from archy.index import build_graph_cached
from archy.parser import ParseResult


@pytest.fixture
def locked_project(tmp_path: Path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").write_text("")
    (app / "a.py").write_text("from app import b\n")
    (app / "b.py").write_text("X = 1\n")
    locked = app / "d.py"
    locked.write_text("from app import a\n")
    locked.chmod(0o000)
    if sys.platform == "win32" or os.access(locked, os.R_OK):
        locked.chmod(0o644)
        pytest.skip("this platform or user ignores file modes")
    yield tmp_path
    locked.chmod(0o644)


def test_cold_build_lists_an_unreadable_file_under_parse_errors(locked_project: Path):
    with pytest.warns(UnparsedFileWarning, match="app/d.py"):
        graph = build_graph(locked_project)
    assert "app.d" in graph.nodes
    assert graph.graph["parse_errors"] == ("app.d",)
    assert list(graph.out_edges("app.d")) == []  # its imports are unknown, not guessed


def test_cached_build_lists_it_too_and_does_not_cache_the_failure(locked_project: Path):
    graph = build_graph_cached(locked_project)
    assert graph.graph["parse_errors"] == ("app.d",)
    (locked_project / "app" / "d.py").chmod(0o644)
    graph = build_graph_cached(locked_project)  # a fixed mode is picked up at once
    assert graph.graph["parse_errors"] == ()
    assert graph.has_edge("app.d", "app.a")


def test_a_file_that_vanished_is_still_skipped_silently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Control: the branch-switch race the skip exists for is unchanged."""
    import archy.graph as graph_module

    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").write_text("")
    gone = app / "gone.py"
    gone.write_text("X = 1\n")
    real = graph_module.parse_file

    def vanish(path: Path) -> ParseResult:
        if path.name == "gone.py":
            path.unlink()
            raise FileNotFoundError(path)
        return real(path)

    monkeypatch.setattr(graph_module, "parse_file", vanish)
    graph = build_graph(tmp_path)
    assert "app.gone" not in graph.nodes
    assert graph.graph["parse_errors"] == ()
