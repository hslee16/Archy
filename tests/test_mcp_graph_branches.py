"""Branch tests for `archy.mcp_runs_graph`: focus direction, depth refusals, edge counts."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.mcp_runs import run_graph, run_graph_focus, run_graph_summary


def test_graph_focus_direction_both_includes_callers_and_dependencies(project_with_caller: Path):
    payload = run_graph_focus(
        project_with_caller,
        modules=["pkg.a"],
        depth=1,
        direction="both",
        internal_only=True,
    )
    ids = {n.id for n in payload.nodes}
    assert {"pkg.a", "pkg.b", "pkg.c"} <= ids


def test_graph_focus_negative_depth_is_refused_with_its_message(acyclic_project: Path):
    with pytest.raises(ValueError, match=r"^depth must be >= 0; got -1$"):
        run_graph_focus(
            acyclic_project, modules=["pkg.a"], depth=-1, direction="in", internal_only=True
        )


def test_graph_negative_depth_is_refused_before_routing(acyclic_project: Path):
    with pytest.raises(ValueError, match=r"^depth must be >= 0; got -1$"):
        run_graph(
            acyclic_project,
            response_format="summary",
            depth=-1,
            internal_only=True,
            max_nodes=500,
            top_n=20,
        )


def test_graph_summary_edge_counts_split_internal_from_external(tmp_path: Path):
    """a -> requests, a -> json, b -> requests, b -> a: three external edges, and the
    one internal edge b -> a must not be counted among them."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("import requests\nimport json\n")
    (pkg / "b.py").write_text("import requests\nfrom pkg.a import x\n")

    summary = run_graph_summary(tmp_path, top_n=10)
    assert summary.external_edge_count == 3
    assert summary.internal_edge_count == 1
