"""Shared setup and generators for the Hegel property tests (https://hegel.dev).

Hegel ships no Intel macOS wheel and needs Python 3.11+, so the dev dependency
carries an environment marker. A property test file therefore starts with

    import pytest

    pytest.importorskip("hegel")

    from tests.hegel_support import digraphs, hegel_test, projects

`tests/test_hegel_setup.py` fails if the skip happens on a platform that should
have Hegel, so it cannot hide a broken install.

Use:

- `@hegel_test(test_cases=N)` instead of `@hegel.test`. Runs are derandomized and
  keep no example database, so a failure reproduces on every machine and nothing
  is written into the tree.
- `tc.draw(digraphs(max_nodes=6))` gives `(nodes, edges)` for graph algorithms;
  `to_digraph` turns it into the `nx.DiGraph` archy takes.
- `tc.draw(projects())` gives a `Project`: modules and the import statements each
  one holds, as data. Write it with `Project.write(root)` and derive the expected
  answer from `Project.statements`, never from archy's output.

Hegel cannot use function-scoped pytest fixtures such as `tmp_path` per case;
use `tempfile.TemporaryDirectory()` inside the test body.

A property only counts if generation reaches the branch it is about. Count the
shapes drawn in a `collections.Counter` and assert on it after the run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import hegel
import hegel.generators as gs
import networkx as nx

PACKAGE = "app"
SYMBOLS = ("f0", "f1", "f2")
EXTERNALS = ("os", "json", "requests")

# The forms an import statement can take. `names` is used by "from" and
# "relative"; each is (name, alias or None).
FORMS = ("import", "import_as", "from", "star", "submodule", "relative", "external")


def hegel_test(*, test_cases: int = 100) -> Callable[[Callable[..., None]], Callable[..., None]]:
    return hegel.test(test_cases=test_cases, derandomize=True, database="")


@hegel.composite
def digraphs(
    tc: hegel.TestCase,
    *,
    min_nodes: int = 1,
    max_nodes: int = 6,
    self_loops: bool = False,
    acyclic: bool = False,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Small directed graphs, dense enough to hold cycles and long chains.

    Every ordered pair is a separate boolean draw, so shrinking removes edges one
    at a time. With `acyclic`, only edges from a lower to a higher index exist.
    """
    n = tc.draw(gs.integers(min_nodes, max_nodes))
    nodes = [f"m{i}" for i in range(n)]
    edges = []
    for i, source in enumerate(nodes):
        for j, target in enumerate(nodes):
            if (i == j and not self_loops) or (acyclic and j < i):
                continue
            if tc.draw(gs.booleans()):
                edges.append((source, target))
    return nodes, edges


def to_digraph(nodes: list[str], edges: list[tuple[str, str]]) -> nx.DiGraph:
    """The graph with the node attributes `build_graph` gives internal modules."""
    graph = nx.DiGraph()
    for node in nodes:
        graph.add_node(node, external=False, is_package=False, path=f"{node}.py")
    graph.add_edges_from(edges)
    return graph


@dataclass(frozen=True)
class ImportStmt:
    """One import statement, as data. `target` is a module, or an external name."""

    form: str
    target: str
    names: tuple[tuple[str, str | None], ...] = ()

    def render(self) -> str:
        parent, _, leaf = self.target.rpartition(".")
        clause = ", ".join(n if a is None else f"{n} as {a}" for n, a in self.names)
        if self.form in ("import", "external"):
            return f"import {self.target}"
        if self.form == "import_as":
            return f"import {self.target} as alias_{leaf}"
        if self.form == "from":
            return f"from {self.target} import {clause}"
        if self.form == "star":
            return f"from {self.target} import *"
        if self.form == "submodule":
            return f"from {parent} import {leaf}"
        return f"from .{leaf} import {clause}"


@dataclass(frozen=True)
class Project:
    """A flat package `app` with modules `app.m0`..., each defining f0, f1 and f2.

    `app/__init__.py` is empty, so nothing is re-exported. A module never imports
    itself. `statements` maps each module to what it imports, in file order.
    """

    modules: tuple[str, ...]
    statements: dict[str, tuple[ImportStmt, ...]]

    def source(self, module: str) -> str:
        lines = [s.render() for s in self.statements[module]]
        lines += [f"def {name}():\n    return 0" for name in SYMBOLS]
        return "\n".join(lines) + "\n"

    def write(self, root: Path) -> Path:
        package = root / PACKAGE
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").write_text("")
        for module in self.modules:
            (package / f"{module.rpartition('.')[2]}.py").write_text(self.source(module))
        return root


@hegel.composite
def import_statements(tc: hegel.TestCase, targets: list[str]) -> ImportStmt:
    """One statement importing one of `targets`, or an external module."""
    form = tc.draw(gs.sampled_from(FORMS))
    if form == "external":
        return ImportStmt(form, tc.draw(gs.sampled_from(EXTERNALS)))
    target = tc.draw(gs.sampled_from(targets))
    if form not in ("from", "relative"):
        return ImportStmt(form, target)
    names = tc.draw(gs.lists(gs.sampled_from(SYMBOLS), min_size=1, max_size=3, unique=True))
    aliased = tuple((n, f"as_{n}" if tc.draw(gs.booleans()) else None) for n in names)
    return ImportStmt(form, target, aliased)


@hegel.composite
def projects(
    tc: hegel.TestCase, *, min_modules: int = 2, max_modules: int = 4, max_statements: int = 3
) -> Project:
    n = tc.draw(gs.integers(min_modules, max_modules))
    modules = [f"{PACKAGE}.m{i}" for i in range(n)]
    statements = {}
    for module in modules:
        others = [m for m in modules if m != module]
        statements[module] = tuple(
            tc.draw(gs.lists(import_statements(others), max_size=max_statements))
        )
    return Project(tuple(modules), statements)
