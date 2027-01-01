"""The collector is off while a tree is parsed, and as it was afterwards (#1976)."""

from __future__ import annotations

import gc
from collections.abc import Iterator
from pathlib import Path

import pytest

from archy import graph, index
from archy.graph_parse import gc_paused


@pytest.fixture(autouse=True)
def _restore_collector() -> Iterator[None]:
    was_enabled = gc.isenabled()
    yield
    gc.enable() if was_enabled else gc.disable()


@pytest.mark.parametrize("enabled", [True, False])
def test_the_collector_is_left_as_it_was_found(enabled: bool):
    gc.enable() if enabled else gc.disable()

    with pytest.raises(RuntimeError), gc_paused():
        assert not gc.isenabled()
        raise RuntimeError

    assert gc.isenabled() is enabled


@pytest.mark.parametrize(
    ("module", "name", "build"),
    [
        (graph, "parse_file", graph.build_graph),
        (index, "parse_file_bytes", index.build_graph_cached),
    ],
    ids=["cold", "cached"],
)
def test_a_build_parses_with_the_collector_off(
    tmp_path: Path, monkeypatch, module, name: str, build
):
    (tmp_path / "__init__.py").write_text("x = 1\n")
    real = getattr(module, name)
    seen: list[bool] = []

    def watched(source):
        seen.append(gc.isenabled())
        return real(source)

    monkeypatch.setattr(module, name, watched)
    gc.enable()

    build(tmp_path)

    assert seen == [False]
    assert gc.isenabled()
