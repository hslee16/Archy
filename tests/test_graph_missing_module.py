"""A module missing from the tree is no edge to the package that holds its importer (#1201)."""

from __future__ import annotations

from pathlib import Path

from archy.cycles import find_cycles
from archy.graph import build_graph
from tests.graph_helpers import _mkpkg


def test_an_import_of_a_module_missing_from_the_tree_adds_no_edge_to_its_parent(tmp_path: Path):
    """A generated `_version.py` that is not checked out is no cycle (#1201).

    `pkg/__init__.py` imports `pkg._version`, which collapsed onto `pkg` and made a
    self-loop; `pkg.core` importing it made a `pkg <-> pkg.core` cycle.
    """
    pkg = _mkpkg(
        tmp_path,
        "pkg",
        "try:\n    from ._version import __version__\nexcept ImportError:\n    pass\n"
        "from .core import run\n",
    )
    (pkg / "core.py").write_text("from ._version import version\ndef run(): pass\n")

    missing = build_graph(tmp_path)
    (pkg / "_version.py").write_text("version = __version__ = '1'\n")
    present = build_graph(tmp_path)

    assert ("pkg", "pkg") not in missing.edges
    assert ("pkg.core", "pkg") not in missing.edges
    assert set(missing.edges) == {("pkg", "pkg.core")}
    assert ("pkg", "pkg._version") in present.edges
    assert not find_cycles(missing)


def test_an_import_of_a_missing_module_from_outside_its_package_still_reaches_the_package(
    tmp_path: Path,
):
    """Only an importer inside the package loses the edge; another package keeps it."""
    _mkpkg(tmp_path, "pkg")
    other = _mkpkg(tmp_path, "other")
    (other / "m.py").write_text("from pkg._generated import value\n")
    # A package whose name merely starts with `pkg` is not inside it.
    _mkpkg(tmp_path, "pkgx", "from pkg._generated import value\n")

    edges = build_graph(tmp_path).edges

    assert ("other.m", "pkg") in edges
    assert ("pkgx", "pkg") in edges
