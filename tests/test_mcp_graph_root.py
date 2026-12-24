"""The graph payload's root is resolved on both MCP routes (#1619)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from archy.graph import build_graph
from archy.mcp_payloads import GraphPayload
from archy.mcp_runs import run_graph_dump


def test_graph_root_is_resolved_on_both_the_cold_and_warm_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("")
    monkeypatch.chdir(tmp_path)
    expected = str(tmp_path.resolve())

    cold = build_graph(Path("."))
    warm = run_graph_dump(Path("."), internal_only=True, max_nodes=100)

    assert cold.graph["root"] == expected
    assert isinstance(warm, GraphPayload)
    assert warm.root == expected


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs extra Windows privilege")
def test_graph_root_resolves_a_symlinked_project(tmp_path: Path):
    real = tmp_path / "real"
    (real / "pkg").mkdir(parents=True)
    (real / "pkg" / "__init__.py").write_text("")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    expected = str(real.resolve())

    cold = build_graph(link)
    warm = run_graph_dump(link, internal_only=True, max_nodes=100)

    assert cold.graph["root"] == expected
    assert isinstance(warm, GraphPayload)
    assert warm.root == expected
