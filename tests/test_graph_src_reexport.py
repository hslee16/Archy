"""Tests for graph: a src-layout re-export written without the `src.` prefix (#1273)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph
from tests.graph_helpers import _src_layout


@pytest.mark.parametrize("alias", ["helper", "helper as exported"])
def test_src_rewrite_reexport_reaches_the_defining_module(tmp_path: Path, alias: str):
    root = _src_layout(tmp_path)
    (root / "src" / "infra" / "__init__.py").write_text(
        f"from infra.cfg import {alias}\n", encoding="utf-8"
    )
    local = alias.split()[-1]
    (root / "src" / "main.py").write_text(
        f"from infra import {local}\n{local}()\n", encoding="utf-8"
    )
    graph = build_graph(root)
    assert sorted(graph.predecessors("src.infra.cfg")) == ["src.infra", "src.main"]
    assert graph.edges["src.main", "src.infra.cfg"]["kinds"] == ("import", "call")
    assert not graph.has_edge("src.main", "src.infra")
