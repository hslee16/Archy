from __future__ import annotations

from pathlib import Path

import networkx as nx
import pytest

from archy.cycles import Cycle, find_cycles, scan_cycles
from archy.graph import build_graph
from archy.mcp_runs import run_cycles


def _g(*edges: tuple[str, str, tuple[int, ...]]) -> nx.DiGraph:
    g: nx.DiGraph = nx.DiGraph()
    for u, v, lines in edges:
        g.add_edge(u, v, lines=lines)
    return g


def _pairs(cycle: Cycle) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in cycle.edges}


def _lines_by_pair(cycle: Cycle) -> dict[tuple[str, str], tuple[int, ...]]:
    return {(e.source, e.target): e.lines for e in cycle.edges}


def _write_two_cycle(pkg: Path, first: str, second: str) -> None:
    """Two modules of `pkg` that import each other."""
    (pkg / f"{first}.py").write_text(f"from pkg.{second} import thing\n")
    (pkg / f"{second}.py").write_text(f"from pkg.{first} import other\n")


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    """An empty `pkg/` package rooted at tmp_path. Tests fill in the .py files."""
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("")
    return pkg_dir


def test_no_cycles_on_dag():
    g = _g(("a", "b", (1,)), ("b", "c", (2,)))
    assert find_cycles(g) == []


def test_two_module_cycle():
    g = _g(("a", "b", (1,)), ("b", "a", (2,)))
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a", "b")
    assert _pairs(cycle) == {("a", "b"), ("b", "a")}


def test_three_module_cycle():
    g = _g(("a", "b", (1,)), ("b", "c", (2,)), ("c", "a", (3,)))
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a", "b", "c")
    assert len(cycle.edges) == 3


def test_disjoint_cycles_sorted_by_size():
    g = _g(
        ("a", "b", (1,)),
        ("b", "c", (2,)),
        ("c", "a", (3,)),
        ("x", "y", (10,)),
        ("y", "x", (11,)),
    )
    cycles = find_cycles(g)
    assert [len(c.modules) for c in cycles] == [3, 2]
    assert cycles[0].modules == ("a", "b", "c")
    assert cycles[1].modules == ("x", "y")


def test_dag_nodes_not_reported():
    g = _g(
        ("a", "b", (1,)),
        ("b", "a", (2,)),
        ("a", "outside", (3,)),
    )
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a", "b")
    assert all(e.target != "outside" for e in cycle.edges)


def test_min_size_filter():
    g = _g(("a", "b", (1,)), ("b", "a", (2,)))
    assert find_cycles(g, min_size=3) == []


def test_self_loop_reported_at_default_min_size():
    g: nx.DiGraph = nx.DiGraph()
    g.add_edge("a", "a", lines=(1,))
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a",)
    assert _pairs(cycle) == {("a", "a")}
    assert cycle.edges[0].lines == (1,)


def test_isolated_node_without_self_loop_not_reported():
    g: nx.DiGraph = nx.DiGraph()
    g.add_node("loner")
    assert find_cycles(g) == []


def test_self_loop_alongside_multi_node_cycle():
    g = _g(("a", "b", (1,)), ("b", "a", (2,)))
    g.add_edge("c", "c", lines=(5,))
    cycles = find_cycles(g)
    sizes = sorted(len(c.modules) for c in cycles)
    assert sizes == [1, 2]
    self_cycle = next(c for c in cycles if c.modules == ("c",))
    assert self_cycle.edges[0].lines == (5,)


def test_edge_lines_preserved():
    g = _g(("a", "b", (1, 4, 9)), ("b", "a", (12,)))
    [cycle] = find_cycles(g)

    assert _lines_by_pair(cycle) == {("a", "b"): (1, 4, 9), ("b", "a"): (12,)}


def test_real_project_with_cycle(tmp_path: Path, pkg: Path):
    _write_two_cycle(pkg, "a", "b")
    g = build_graph(tmp_path)
    cycles = find_cycles(g)
    assert any(c.modules == ("pkg.a", "pkg.b") for c in cycles)


def test_real_project_dag_clean(tmp_path: Path, pkg: Path):
    (pkg / "a.py").write_text("from pkg.b import thing\n")
    (pkg / "b.py").write_text("")
    g = build_graph(tmp_path)
    assert find_cycles(g) == []


def test_cycle_excludes_attached_dag_branches():
    g = _g(
        ("entry", "a", (1,)),
        ("a", "b", (2,)),
        ("b", "a", (3,)),
        ("a", "leaf", (4,)),
    )
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a", "b")
    pairs = _pairs(cycle)
    assert pairs == {("a", "b"), ("b", "a")}
    assert ("entry", "a") not in pairs
    assert ("a", "leaf") not in pairs


def test_cycle_includes_self_loop_on_member():
    g = _g(("a", "b", (1,)), ("b", "a", (2,)), ("a", "a", (5,)))
    [cycle] = find_cycles(g)
    assert cycle.modules == ("a", "b")
    pairs = _pairs(cycle)
    assert ("a", "a") in pairs


def test_same_sized_cycles_sorted_by_qualname():
    g = _g(
        ("z1", "z2", (1,)),
        ("z2", "z1", (2,)),
        ("a1", "a2", (3,)),
        ("a2", "a1", (4,)),
    )
    cycles = find_cycles(g)
    assert [c.modules[0] for c in cycles] == ["a1", "z1"]


def test_min_size_does_not_gate_self_loops():
    # min_size only filters multi-node SCCs; self-loops are real cycles
    # regardless. min_size=99 still surfaces a self-loop.
    g: nx.DiGraph = nx.DiGraph()
    g.add_edge("a", "a", lines=(1,))
    g.add_edge("b", "c", lines=(2,))
    g.add_edge("c", "b", lines=(3,))
    cycles = find_cycles(g, min_size=99)
    sizes = sorted(len(c.modules) for c in cycles)
    assert sizes == [1]
    assert cycles[0].modules == ("a",)


def test_real_project_two_independent_cycles(tmp_path: Path, pkg: Path):
    _write_two_cycle(pkg, "a", "b")
    _write_two_cycle(pkg, "x", "y")
    g = build_graph(tmp_path)
    cycles = find_cycles(g)
    pair_modules = sorted(c.modules for c in cycles)
    assert pair_modules == [("pkg.a", "pkg.b"), ("pkg.x", "pkg.y")]


def test_real_project_reexport_mediated_cycle(tmp_path: Path, pkg: Path):
    # `__init__` re-exports only `Foo`, so `from pkg import Bar` cannot resolve
    # through a re-export and falls back to `pkg`: a genuine pkg <-> pkg.a cycle.
    (pkg / "__init__.py").write_text("from .a import Foo\n")
    (pkg / "a.py").write_text("from pkg import Bar\nclass Foo: ...\n")
    (pkg / "b.py").write_text("class Bar: ...\n")
    g = build_graph(tmp_path)
    cycles = find_cycles(g)
    cycle_module_sets = [set(c.modules) for c in cycles]
    assert any({"pkg", "pkg.a"}.issubset(m) for m in cycle_module_sets)


def test_real_cycle_through_a_shift_jis_module(tmp_path: Path, pkg: Path):
    """機能 in Shift-JIS contains a 0x5C byte that reads as a backslash to a
    UTF-8 grammar, so pkg.a's imports vanished behind a parse error and a real
    two-module cycle was reported as clean (#649)."""
    a = pkg / "a.py"
    a.write_bytes(
        "# -*- coding: shift_jis -*-\nLABEL = '機能'\nfrom pkg import b\n".encode("shift_jis")
    )
    assert b"\x5c'" in a.read_bytes()  # the fixture must exercise the bug
    (pkg / "b.py").write_text("from pkg import a\n")
    g = build_graph(tmp_path)
    cycles = find_cycles(g)
    assert any(c.modules == ("pkg.a", "pkg.b") for c in cycles)


def test_extension_module_with_pyi_is_not_a_false_cycle(tmp_path: Path, pkg: Path):
    """#665: importing a compiled extension (+ .pyi stub) must not fake a cycle.

    Discovery used to see only ``*.py``, so ``from ._speedups import fast``
    collapsed onto the package and ``pkg <-> pkg.api`` looked like a cycle.
    """
    (pkg / "__init__.py").write_text("from .api import fast\n")
    (pkg / "api.py").write_text("from ._speedups import fast\n")
    (pkg / "_speedups.pyi").write_text("def fast() -> str: ...\n")
    so_path = pkg / "_speedups.cpython-312-x86_64-linux-gnu.so"
    so_path.write_bytes(b"\x00ELF")
    assert so_path.is_file()
    assert not (pkg / "_speedups.py").exists()

    g = build_graph(tmp_path)
    assert "pkg._speedups" in g
    assert ("pkg.api", "pkg._speedups") in g.edges
    assert find_cycles(g) == []

    result = run_cycles(tmp_path, min_size=2, internal_only=True)
    assert isinstance(result, list)  # exclusion is off, so the bare-list shape
    assert [c.model_dump() for c in result] == []


def test_pyi_only_stub_without_extension_is_an_internal_leaf(tmp_path: Path, pkg: Path):
    """#665: a ``.pyi`` with no ``.py`` twin is still an internal leaf module."""
    (pkg / "__init__.py").write_text("")
    (pkg / "api.py").write_text("from ._types import Label\n")
    (pkg / "_types.pyi").write_text("Label = str\n")
    assert not (pkg / "_types.py").exists()

    g = build_graph(tmp_path)
    assert "pkg._types" in g
    assert ("pkg.api", "pkg._types") in g.edges
    assert find_cycles(g) == []


def _guarded_pair(tmp_path: Path, b_source: str) -> nx.DiGraph:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from pkg import b\n")
    (pkg / "b.py").write_text(b_source)
    return build_graph(tmp_path)


def test_scan_cycles_leaves_out_a_type_checking_only_edge_and_counts_it(tmp_path: Path):
    g = _guarded_pair(
        tmp_path, "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg import a\n"
    )
    assert g["pkg.b"]["pkg.a"]["type_checking_only"] is True
    assert g["pkg.a"]["pkg.b"]["type_checking_only"] is False

    off = scan_cycles(g)
    assert [(c.modules, c.type_checking_edges) for c in off.cycles] == [(("pkg.a", "pkg.b"), 1)]
    assert off.excluded_type_checking_edges == 0

    on = scan_cycles(g, exclude_type_checking=True)
    assert on.cycles == ()
    assert on.excluded_type_checking_edges == 1


_GUARDED = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg import a\n"
# Calls that cannot reach `pkg.a` when the program runs: nothing binds `a` then (#1828).
NO_RUNTIME_CALL = {
    "a call inside the guard": _GUARDED + "    a.go()\n",
    "a call through a name only the guard binds": _GUARDED + "def f():\n    return a.go()\n",
    "a runtime fallback that is no import": _GUARDED + "else:\n    a = object()\na.go()\n",
}


@pytest.mark.parametrize("b_source", NO_RUNTIME_CALL.values(), ids=NO_RUNTIME_CALL.keys())
def test_a_call_only_a_type_checker_follows_leaves_the_edge_type_checking_only(
    tmp_path: Path, b_source: str
):
    edge = _guarded_pair(tmp_path, b_source)["pkg.b"]["pkg.a"]
    assert "call" in edge["kinds"], "fixture must reach the call edge"
    assert edge["type_checking_only"] is True


# Calls that do run against `pkg.a`: a runtime import binds the name they start from.
RUNTIME_CALL = {
    "a runtime import beside the guarded one": _GUARDED + "from pkg import a\na.go()\n",
    "a runtime import written first": "from pkg import a\n" + _GUARDED + "a.go()\n",
    "a call under the else of the guard": _GUARDED + "else:\n    from pkg import a\n    a.go()\n",
    "the package is bound at runtime": "import pkg\n" + _GUARDED + "pkg.a.go()\n",
}


@pytest.mark.parametrize("b_source", RUNTIME_CALL.values(), ids=RUNTIME_CALL.keys())
def test_a_call_that_runs_makes_the_edge_a_runtime_dependency(tmp_path: Path, b_source: str):
    g = _guarded_pair(tmp_path, b_source)
    assert "call" in g["pkg.b"]["pkg.a"]["kinds"], "fixture must reach the call edge"
    assert g["pkg.b"]["pkg.a"]["type_checking_only"] is False
    assert g["pkg.b"]["pkg.a"]["call_count"] == 1
    assert len(scan_cycles(g, exclude_type_checking=True).cycles) == 1


def test_a_guarded_call_on_a_runtime_import_keeps_the_edge_a_runtime_one(tmp_path: Path):
    """The import runs, so the edge does; the call under the guard is still counted on it."""
    g = _guarded_pair(tmp_path, "from pkg import a\nif TYPE_CHECKING:\n    a.go()\n")
    edge = g["pkg.b"]["pkg.a"]
    assert (edge["type_checking_only"], edge["call_count"]) == (False, 1)


def test_a_call_only_edge_under_the_guard_is_type_checking_only(tmp_path: Path):
    """`import pkg` runs; `pkg.a.go()` under the guard is the only thing that names `pkg.a`."""
    g = _guarded_pair(tmp_path, "import pkg\nif TYPE_CHECKING:\n    pkg.a.go()\n")
    edge = g["pkg.b"]["pkg.a"]
    assert (edge["kinds"], edge["type_checking_only"]) == (("call",), True)


def test_a_name_bound_both_ways_is_called_where_the_runtime_import_points(tmp_path: Path):
    """`X` is `real.X` when the program runs, though the guarded import is written last."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "real.py").write_text("def X(): ...\n")
    (pkg / "stub.py").write_text("def X(): ...\n")
    (pkg / "main.py").write_text(
        "from pkg import real as m\nif TYPE_CHECKING:\n    from pkg import stub as m\nm.X()\n"
    )
    g = build_graph(tmp_path)
    flags = {end: g["pkg.main"][end]["type_checking_only"] for end in ("pkg.real", "pkg.stub")}
    assert flags == {"pkg.real": False, "pkg.stub": True}
    assert g["pkg.main"]["pkg.real"]["call_count"] == 1


def test_find_cycles_is_unchanged_by_type_checking_edges(tmp_path: Path):
    g = _guarded_pair(
        tmp_path, "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg import a\n"
    )
    assert [c.modules for c in find_cycles(g)] == [("pkg.a", "pkg.b")]


def test_find_cycles_counts_guarded_edges_and_names_each_edge_source_file():
    graph = nx.DiGraph()
    graph.graph["relative_paths"] = {"a": "src/a.py", "b": "src/b.py"}
    graph.add_edge("a", "b", type_checking_only=True)
    graph.add_edge("b", "a")

    [cycle] = find_cycles(graph)

    assert cycle.type_checking_edges == 1
    assert [(e.source, e.path) for e in cycle.edges] == [("a", "src/a.py"), ("b", "src/b.py")]
